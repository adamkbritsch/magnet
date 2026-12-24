import SwiftUI

/// Settings > AI. What is typed goes to the NAS; nothing of it is kept on this Mac.
struct AISettingsView: View {
    @ObservedObject var model: NasModel
    @StateObject private var page: AIPage

    init(model: NasModel, page: AIPage? = nil) {
        self.model = model
        _page = StateObject(wrappedValue: page ?? AIPage(model))
    }

    private var connection: NasDecider.Connection? { model.decider?.connection }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                form
                Divider()
                jobs
                if page.taste != nil {
                    Divider()
                    taste
                }
                Divider()
                AIRow(label: "Film and show data") { Text(AIWords.imdb).font(.system(size: 12)).textSelection(.enabled) }
            }
            .padding(18)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .task {
            while !Task.isCancelled {
                await page.look()
                try? await Task.sleep(for: .seconds(connection?.test?.running == true ? 3 : 20))
            }
        }
    }

    // MARK: The connection

    @ViewBuilder private var form: some View {
        let service = page.form.service
        AIRow(label: "Service") {
            Picker("Service", selection: Binding(get: { service }, set: { page.pick($0) })) {
                ForEach(AIForm.Service.allCases) { Text($0.title).tag($0) }
            }
            .labelsHidden().fixedSize()
        }
        if service.address == nil {
            AIRow(label: "Address", hint: service == .own ? AIWords.addressHint : AIWords.otherHint) {
                field("Address", service == .own ? "http://192.168.1.20:11434" : "https://ai.example.com/v1", $page.form.address)
            }
        }
        if page.takesKey {
            AIRow(label: "API key", hint: service.keyHint) {
                HStack(spacing: 8) {
                    SecureField(page.keySaved ? "Paste another one to replace it" : "Paste your key", text: $page.key)
                        .textFieldStyle(.roundedBorder).font(.system(size: 12))
                    if page.keySaved, page.key.isEmpty { quiet("Saved") }
                }
            }
        } else if model.decider?.keys == false || page.keySaved {
            AIRow(label: "API key", hint: model.decider?.keys == false ? AIWords.noWay : nil) { if page.keySaved { quiet("Saved") } }
        }
        AIRow(label: "Model", hint: AIWords.modelHint) { field("Model", "", $page.form.model) }
        if service != .own {
            AIRow(label: "Monthly limit", hint: AIWords.limitHint) {
                HStack(spacing: 8) {
                    TextField("", text: limit).textFieldStyle(.roundedBorder).font(.system(size: 12)).multilineTextAlignment(.trailing).frame(width: 130)
                        .accessibilityLabel("Monthly limit in tokens")
                    quiet("tokens" + (used.map { ", \($0.formatted()) used this month" } ?? ""))
                }
            }
        }
        if let question = page.question { agree(question) } else if page.changed || page.said[.connect] != nil || page.busy.contains(.connect) { connect }
        // Of the address in the form: with another service picked, this would be about the wrong one.
        if let connection, connection.address == page.form.sentAddress {
            let mark = NasWords.tested(connection)
            AIRow(label: "Connection") {
                HStack(spacing: 8) {
                    Text(mark.text).font(.system(size: 12)).foregroundStyle(mark.needsOwner ? Theme.orange : Color.primary)
                        .fixedSize(horizontal: false, vertical: true)
                    if connection.test?.running == true || page.busy.contains(.test) {
                        ProgressView().controlSize(.small)
                    } else {
                        Button("Test") { Task { await page.test() } }
                    }
                }
                problem(.test)
            }
        }
    }

    private var connect: some View {
        HStack(spacing: 10) {
            if page.busy.contains(.connect) {
                ProgressView().controlSize(.small)
            } else if page.changed {
                if let missing = page.form.missing { quiet(missing) } else { Button("Connect") { Task { await page.connect() } } }
            }
            problem(.connect)
        }
    }

    private func agree(_ question: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(question).font(.system(size: 12)).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                Button("Cancel") { page.question = nil }
                Button(AIWords.agree) { Task { await page.connect(agreed: true) } }
            }
        }
    }

    /// What was used, of the address in the form.
    private var used: Int? { connection?.address == page.form.sentAddress ? model.decider?.tokens.used : nil }

    private var limit: Binding<String> {
        Binding(get: { page.form.tokens == 0 ? "" : page.form.tokens.formatted() },
                set: { page.form.tokens = Int($0.filter(\.isASCII).filter(\.isNumber).prefix(12)) ?? 0 })
    }

    private func field(_ name: String, _ example: String, _ text: Binding<String>) -> some View {
        TextField(example, text: text).textFieldStyle(.roundedBorder).font(.system(size: 12, design: .monospaced)).accessibilityLabel(name)
    }

    /// Why something wasn't done, beside what it is about.
    @ViewBuilder private func problem(_ job: AIPage.Job) -> some View {
        if let said = page.said[job] {
            Text(said).font(.system(size: 11)).foregroundStyle(Theme.orange).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func quiet(_ text: String) -> some View { Text(text).font(.system(size: 12)).foregroundStyle(.secondary) }

    // MARK: What it does

    @ViewBuilder private var jobs: some View {
        Text("What it does").font(.system(size: 13, weight: .semibold)).accessibilityAddTraits(.isHeader)
        if let d = model.decider {
            let stage = d.choose.stage, limit = d.choose.limit
            if AIStage.shown(d.choose, canLeave: model.canLeave) {
                job(AIWords.choose, AIStage.note(d.choose), on: stage != "off", .stage) { await page.choose(on: $0, ask: true) }
                if AIStage.asks(stage: stage, limit: limit) {
                    job(AIWords.ask, AIWords.askHint, on: stage == "ask", .stage) { await page.choose(on: true, ask: $0) }.padding(.leading, 20)
                }
                problem(.stage).padding(.init(top: -10, leading: 20, bottom: 0, trailing: 0))
            }
            PlainPart(rule: nil).frame(height: 29)
            // The NAS has no switch for this one yet.
            HStack(spacing: 8) {
                Text(AIWords.rows).font(.system(size: 12))
                quiet(d.rows.on ? "On" : "Off")
            }
        }
        if model.has.contains(.message), let writing = model.writing {
            job(AIWords.write, AIWords.writeHint, on: writing.write, .write) { await page.write($0) }
            problem(.write).padding(.init(top: -10, leading: 20, bottom: 0, trailing: 0))
        }
        note(AIWords.staying)
    }

    /// While the NAS is being asked, the spinner is where the box was.
    private func job(_ title: String, _ hint: String?, on: Bool, _ job: AIPage.Job, _ set: @escaping (Bool) async -> Void) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            if page.busy.contains(job) {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.mini).frame(width: 14, height: 14)
                    Text(title).font(.system(size: 12))
                }
                .accessibilityElement(children: .ignore).accessibilityLabel("\(title): under way")
            } else {
                Toggle(title, isOn: Binding(get: { on }, set: { now in Task { await set(now) } })).toggleStyle(.checkbox).font(.system(size: 12))
            }
            if let hint { note(hint).padding(.leading, 20) }
        }
    }

    private func note(_ text: String) -> some View {
        Text(text).font(.system(size: 10)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    // MARK: The owner's lines

    private var taste: some View {
        AIRow(label: AIWords.taste) {
            VStack(alignment: .leading, spacing: 6) {
                TextEditor(text: Binding(get: { page.taste ?? "" }, set: { page.taste = $0 }))
                    .font(.system(size: 12)).scrollContentBackground(.hidden).padding(6).frame(height: 96)
                    .background(RoundedRectangle(cornerRadius: 5).fill(Color(nsColor: .textBackgroundColor)))
                    .overlay(RoundedRectangle(cornerRadius: 5).strokeBorder(Theme.border))
                    .accessibilityLabel(AIWords.taste)
                note(AIWords.tasteHint)
                if let connection, let goes = AIForm.tasteNote(home: connection.home) { Text(goes).font(.system(size: 11)) }
                if page.savingTaste || page.tasteChanged || page.tasteSaid != nil {
                    HStack(spacing: 10) {
                        if page.savingTaste {
                            ProgressView().controlSize(.small)
                        } else if page.tasteChanged {
                            Button("Save") { Task { await page.saveTaste() } }
                        }
                        if let said = page.tasteSaid {
                            Text(said).font(.system(size: 11)).foregroundStyle(Theme.orange).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                if let there = page.tasteThere {
                    Text(AIWords.tasteThere).font(.system(size: 11))
                    Text(there.isEmpty ? "No lines" : there).font(.system(size: 12)).foregroundStyle(.secondary).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }
}

/// A setting as the other tabs have them.
private struct AIRow<Content: View>: View {
    let label: String
    var hint: String?
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label).font(.system(size: 11, weight: .medium))
            content
            if let hint { Text(hint).font(.system(size: 10)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
        }
    }
}
