import Foundation

extension NasModel {
    /// Keep, from any page.
    func keep(_ t: NasTitle) async {
        await move(t, stays: true)
    }
}
