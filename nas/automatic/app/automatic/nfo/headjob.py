"""W4 Task 21 step 4 (the hub's A39), the NAS side of the seedbox worker's head jobs: a job names a probe
torrent's hash and one of its files, the worker copies that file's first HEAD_BYTES to results/<id>.head,
and this reads and parses the copy. Only that job's own result files are ever deleted."""
from .probe import HEAD_BYTES, evidence, read_header


class HeadJobs:
    def __init__(self, ctx):
        self.ctx = ctx

    def _jobs(self):
        from .check import HEAD_JOBS_KEY
        return self.ctx.store.get(HEAD_JOBS_KEY, {}) or {}

    def _put(self, jobs):
        from .check import HEAD_JOBS_KEY
        self.ctx.store.put(HEAD_JOBS_KEY, jobs)

    def submit(self, infohash, file) -> str:
        """Up through the relay; on record before it is sent, so a crash leaves nothing unaccounted for."""
        from .check import _iso, new_job_id, now_of, put_job
        jid = new_job_id("head")
        jobs = self._jobs()
        jobs[jid] = {"at": _iso(now_of(self.ctx)), "infohash": str(infohash).lower()}
        self._put(jobs)
        put_job(self.ctx, {"id": jid, "kind": "head", "hash": str(infohash).lower(), "file": file})
        return jid

    def result(self, jid):
        """None while the worker hasn't answered; {"attrs": {...}} (the header's evidence, maybe empty) or
        {"error": ...} once it has. Read once and kept until its files are gone."""
        from .check import fetch_result, now_of, result_saved
        from .constants import WORKER_ROOT
        jobs = self._jobs()
        job = jobs.get(jid)
        if job is None:
            return {"error": "job lost"}
        if job.get("saved"):
            return job.get("out")
        res = fetch_result(self.ctx, jid)
        if res is None:
            return None
        if res.get("error"):
            out = {"error": str(res["error"])}
            job["head_gone"] = True             # no copy is written with an error
        else:
            try:
                data = self.ctx.relay.fetch(f"{WORKER_ROOT}/results/{jid}.head", limit=HEAD_BYTES)
            except Exception:
                out = {"error": "head not readable"}
            else:
                out = {"attrs": evidence(read_header(data))}
        job.update(saved=True, out=out)
        self._put(jobs)
        result_saved(self.ctx, now_of(self.ctx))
        return out

    def cancel(self, jid) -> None:
        """Given up: dropped as a stale job is, so its job file goes now and anything it writes late later."""
        from .check import DROPPED_SUFFIX, HEAD_JOBS_KEY, _iso, now_of
        jobs = self._jobs()
        if jobs.pop(jid, None) is None:
            return
        self._put(jobs)
        gone = self.ctx.store.get(HEAD_JOBS_KEY + DROPPED_SUFFIX, {}) or {}
        gone[jid] = {"at": _iso(now_of(self.ctx)), "job": False, "tries": 0}
        self.ctx.store.put(HEAD_JOBS_KEY + DROPPED_SUFFIX, gone)

    def tidy(self, now) -> None:
        """Each runner tick: a read job's copy, then its result, are deleted (a failed delete is tried on the
        next tick); stale and cancelled jobs are cleared as the other worker jobs are."""
        from .check import DROP_TRIES, HEAD_JOBS_KEY, delete_result, delete_worker_file, drop_stale_and_watch
        jobs = self._jobs()
        for jid, job in list(jobs.items()):
            if not job.get("saved"):
                continue
            if not job.get("head_gone"):
                if delete_worker_file(self.ctx, HEAD_JOBS_KEY, jid, "results", ".head"):
                    job["head_gone"] = True
                else:                           # a copy that was never there can't be deleted: tried, then let be
                    job["head_tries"] = job.get("head_tries", 0) + 1
                    job["head_gone"] = job["head_tries"] >= DROP_TRIES
            if job.get("head_gone") and delete_result(self.ctx, HEAD_JOBS_KEY, jid):
                del jobs[jid]
        self._put(jobs)
        drop_stale_and_watch(self.ctx, HEAD_JOBS_KEY, jobs, now)
        self._put(jobs)
