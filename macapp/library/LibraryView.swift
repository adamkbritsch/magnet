import SwiftUI

/// Library: what stays, what visits and what left.
struct LibraryView: View {
    @ObservedObject var model: NasModel
    var body: some View { NasPageFrame { PageHeading(title: "Library") } }
}
