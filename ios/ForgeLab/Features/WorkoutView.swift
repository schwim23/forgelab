import SwiftUI

/// One move at a time, read from the floor with the phone on its stand. Every button goes through
/// `WorkoutCommands`, the same calls voice will make in M3.
struct WorkoutView: View {
    @Environment(AppModel.self) private var app
    let controller: WorkoutController
    @State private var ending = false
    @State private var noting = false
    @State private var noteText = ""
    @State private var tvHelp = false

    var body: some View {
        let w = controller.workout
        let now = controller.now
        Group {
            if w.isFinished {
                SummaryView(controller: controller)
            } else if let card = w.current {
                VStack(spacing: 0) {
                    top(w, card, now)
                    voiceLine
                    if let problem = app.watch.problem {
                        Text(problem).font(.footnote).foregroundStyle(Color.ash).lineLimit(3)
                            .multilineTextAlignment(.center).padding(.top, 4)
                    }
                    Spacer(minLength: 8)
                    center(w, card, now).layoutPriority(1)  // the room goes to the move first, then to the gaps around it
                    Spacer(minLength: 8)
                    if app.voice.showsHoldButton { HoldToTalk(voice: app.voice) }
                    controls(card)
                    strip(w, now)
                }
                .padding(.horizontal, 18)
                .padding(.bottom, 8)
            }
        }
        .background(Color.coal.ignoresSafeArea())
        .onAppear {
            app.workoutOnScreen = true
            if !w.isFinished { controller.attach() }
        }
        .onDisappear {
            app.workoutOnScreen = false
            controller.hide()
        }
        .confirmationDialog("End the workout?", isPresented: $ending, titleVisibility: .visible) {
            Button("End it and go to the summary", role: .destructive) { controller.end() }
        }
        .alert("Show it on your Apple TV", isPresented: $tvHelp) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(app.airPlayConnected
                 ? "It's on the TV now. Keep using the phone as the remote; stop from Control Center > Screen Mirroring."
                 : "Open Control Center, tap Screen Mirroring and pick your Apple TV. The TV shows the workout big; the phone stays the controller.")
        }
        .alert("Note", isPresented: $noting) {
            TextField("How it feels, or anything to remember", text: $noteText)
            Button("Save") { controller.note(noteText); noteText = "" }
            Button("Cancel", role: .cancel) { noteText = "" }
        }
    }

    // MARK: Top: part and time left

    private func top(_ w: Workout, _ card: Card, _ now: Date) -> some View {
        HStack {
            Button("Hide", systemImage: "chevron.down") { app.showWorkout = false }
                .labelStyle(.iconOnly).font(.title2)
            Text(card.partKind.partName + (card.rounds > 1 ? ", round \(card.round) of \(card.rounds)" : ""))
                .font(.title3.bold()).foregroundStyle(Color.ember)
            Spacer()
            Text("\(clock(w.timeLeft(at: now))) left").font(.title3.bold()).monospacedDigit()
            Button(app.voice.on ? "Voice on" : "Voice off", systemImage: app.voice.on ? "mic.fill" : "mic.slash") {
                Task { await app.voice.toggle(controller) }
            }
            .labelStyle(.iconOnly).font(.title2)
            .foregroundStyle(app.voice.on ? Color.ember : Color.ash)
            if app.cast.available { CastButton().frame(width: 28, height: 28).accessibilityLabel("Cast to a TV") }
            MoreMenu(tvHelp: $tvHelp, noting: $noting, ending: $ending)
        }
        .padding(.top, 8)
    }

    /// What the coach last heard and said, small, under the top bar.
    @ViewBuilder private var voiceLine: some View {
        let v = app.voice
        if v.on {
            VStack(spacing: 2) {
                HStack(spacing: 6) {
                    Label(v.routeLine, systemImage: v.route.isPhone ? "iphone.radiowaves.left.and.right" : "airpods")
                    MicLevel(level: v.level)
                }
                .font(.footnote).foregroundStyle(Color.ash)
                if !v.listening {
                    Text(v.status).font(.callout.bold()).foregroundStyle(Color.ember)  // what's stopping it, kept in view
                }
                if let partial = v.partial {
                    Text(partial).font(.callout).foregroundStyle(Color.ash)
                } else if let heard = v.heard {
                    Text("“\(heard)”").font(.callout)
                }
                if let passed = v.passedOver { Text(passed).font(.footnote).foregroundStyle(Color.ash) }
                if let said = v.said { Text(said).font(.callout).foregroundStyle(Color.ash) }
            }
            .lineLimit(1)
            .frame(maxWidth: .infinity)
            .padding(.top, 4)
            .accessibilityElement(children: .combine)
        }
    }

    // MARK: Center: the move, the set, the target, what's next

    @ViewBuilder private func center(_ w: Workout, _ card: Card, _ now: Date) -> some View {
        // With photos, the words and the clock give up some room for them.
        let pair = app.photos.pair(card.exerciseId)
        VStack(spacing: 10) {
            Text(card.name)
                .font(.system(size: pair == nil ? 52 : 42, weight: .heavy))
                .multilineTextAlignment(.center)
                .minimumScaleFactor(0.5).lineLimit(pair == nil ? 3 : 2)
            if let side = card.sideLine {
                Text(side)
                    .font(.system(size: pair == nil ? 34 : 26, weight: .heavy)).foregroundStyle(Color.coal)
                    .lineLimit(1).minimumScaleFactor(0.6)
                    .padding(.horizontal, 18).padding(.vertical, 6)
                    .background(Color.ember, in: .capsule)
            }
            if let set = card.setLine {
                Text(set)
                    .font(.system(size: pair == nil ? 30 : 24, weight: .bold)).foregroundStyle(Color.ash)
            }
            if let target = target(card) {
                Text(target).font(.system(size: 34, weight: .semibold)).monospacedDigit()
            }
            // With reps to log there's less room left: the photos and the clock share a line.
            let tight = card.isTimed && (card.logsReps || w.unlogged != nil)
            let photos = pair.map { MovePhotos(pair: $0, made: app.photos.made.contains(card.exerciseId ?? ""), height: tight ? 120 : nil) }
            let ring = Ring(workout: w, card: card, now: now, size: tight ? 120 : pair == nil ? 230 : 160)
            if tight {
                HStack(spacing: 16) { photos; ring }
            } else {
                photos.layoutPriority(-1)
                if card.isTimed { ring }
            }
            if let cue = card.cue, card.kind != .rest || card.isPaced || card.getsReady { Text(cue).font(.title3).foregroundStyle(Color.ash).multilineTextAlignment(.center) }
            if let next = w.nextName {
                Text("Next: \(next)").font(.title3.bold()).foregroundStyle(Color.ash).padding(.top, pair == nil ? 6 : 0)
                    .lineLimit(pair == nil ? nil : 1).minimumScaleFactor(0.7)
            }
        }
        .frame(maxWidth: .infinity)
    }

    private func target(_ card: Card) -> String? { card.target }

    // MARK: Buttons, for when voice isn't handy

    @ViewBuilder private func controls(_ card: Card) -> some View {
        @Bindable var c = controller
        VStack(spacing: 12) {
            if controller.workout.isPaused {
                Button("Resume") { controller.resume() }.buttonStyle(Primary())
            } else if let late = controller.workout.unlogged, !card.logsReps {
                // Its time ran out: say what you did while the next one gets going, or don't.
                Text("\(late.name): how many?").font(.headline).foregroundStyle(Color.ash)
                repsStepper
                HStack(spacing: 12) {
                    Button("Log it") { controller.done(reps: nil, weight: nil) }.buttonStyle(Primary())
                    Button("Next") { controller.next() }.buttonStyle(Primary(color: .white.opacity(0.85)))
                }
            } else if card.logsReps {
                repsStepper
                HStack(spacing: 12) {
                    Stepper(value: Binding(get: { controller.weight ?? 0 }, set: { controller.weight = $0 > 0 ? $0 : nil }),
                            in: 0...500, step: weightStep(card)) {
                        Text(controller.weight.map { "\(number($0)) lb" } ?? "No weight").font(.title2.bold()).monospacedDigit()
                    }
                    .accessibilityLabel("Weight")
                }
                Button(card.doneLabel) { controller.done(reps: nil, weight: nil) }.buttonStyle(Primary())
            } else if card.isTimed && !controller.workout.isRunning {
                Button(card.kind != .run ? "Start" : card.onTreadmill ? "Start the run" : "Start the interval") { controller.startClock() }
                    .buttonStyle(Primary())
            } else if card.kind == .run && !card.onTreadmill {
                // Bike or bodyweight: a timer and an effort, no speed to set.
                Button("Interval done") { controller.next() }.buttonStyle(Primary())
            } else if card.kind == .run {
                HStack {
                    Button("Slower", systemImage: "minus") { controller.setSpeed(mph: (speed ?? 0) - 0.1) }
                    Text("I'm at \(mph(speed ?? 0)) mph").font(.title2.bold()).monospacedDigit().frame(maxWidth: .infinity)
                    Button("Faster", systemImage: "plus") { controller.setSpeed(mph: (speed ?? 0) + 0.1) }
                }
                .labelStyle(.iconOnly).font(.title).buttonStyle(.bordered)
                Button("Run done") { controller.next() }.buttonStyle(Primary())
            } else if card.kind == .rest {
                HStack(spacing: 12) {
                    Button("30 more seconds") { controller.moreRest(seconds: 30) }.buttonStyle(Primary(color: .white.opacity(0.85)))
                    Button("Next") { controller.next() }.buttonStyle(Primary())
                }
            } else {
                Button(card.isTimed ? "Next" : card.doneLabel) { controller.next() }.buttonStyle(Primary())
            }
            HStack {
                if !card.swapOptions.isEmpty, card.exerciseId != nil {
                    Menu("Swap") {
                        ForEach(card.swapOptions, id: \.self) { choice in Button(choice.name) { controller.swap(to: choice) } }
                    }
                }
                Spacer()
                if card.kind != .rest { Button("Skip") { controller.skip() } }
                Spacer()
                if !controller.workout.isPaused { Button("Pause") { controller.pause() } }
            }
            .font(.title3.bold())
            .buttonStyle(.bordered)
        }
    }

    private var repsStepper: some View {
        @Bindable var c = controller
        return Stepper(value: $c.reps, in: 0...100) {
            Text("\(controller.reps) reps").font(.title2.bold()).monospacedDigit()
        }
        .accessibilityLabel("Reps")
        .accessibilityIdentifier("repsStepper")
    }

    private var speed: Double? { controller.workout.mph }

    private func weightStep(_ card: Card) -> Double {
        // PowerBlock steps are 2.5 lb on upper-body moves; lower-body lifts move in 5 lb.
        ["lower", "full"].contains(controller.workout.focus) && card.partKind == "strength" ? 5 : 2.5
    }

    // MARK: Bottom strip

    private func strip(_ w: Workout, _ now: Date) -> some View {
        HStack {
            Label(clock(w.active(at: now)), systemImage: "stopwatch")
            Spacer()
            Label("\(w.sets.count) sets", systemImage: "dumbbell")
            Spacer()
            if (w.intervalSeconds ?? 0) > 0 && w.runMiles == 0 {
                Label(clock(w.intervalSeconds ?? 0), systemImage: w.cards.contains { $0.mode == "bike" } ? "figure.indoor.cycle" : "figure.run")
            } else {
                Label("\(miles(w.runMiles)) mi", systemImage: "figure.run")
            }
            Spacer()
            Label(controller.heartRate.map(String.init) ?? "–", systemImage: "heart.fill")
                .foregroundStyle(controller.heartRate == nil ? Color.ash : Color.heartZone(controller.heartZone))
        }
        .font(.headline).monospacedDigit()
        .padding(.top, 12)
        .foregroundStyle(.white.opacity(0.85))
    }
}

/// The running workout at the bottom of every tab: what you're on and its clock. Tap to go back to it.
struct WorkoutBar: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if let c = app.workout {
            Button { app.openWorkout() } label: {
                HStack(spacing: 12) {
                    Image(systemName: c.workout.isFinished ? "checkmark.circle.fill" : "dumbbell.fill")
                    VStack(alignment: .leading, spacing: 0) {
                        Text(c.workout.isFinished ? "Finish the summary" : "Back to the workout").font(.headline)
                        if !c.workout.isFinished, let card = c.workout.current {
                            Text(card.fullName).font(.subheadline).lineLimit(1)
                        }
                    }
                    Spacer()
                    if let left = c.workout.remaining(at: c.now) { Text(clock(left)).font(.title3.bold()).monospacedDigit() }
                    Image(systemName: "chevron.up").font(.headline)
                }
                .padding(.horizontal, 16).padding(.vertical, 10)
                .frame(maxWidth: .infinity)
                .foregroundStyle(Color.coal)
                .background(Color.ember, in: .rect(cornerRadius: 16))
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 12).padding(.bottom, 6)
            .accessibilityIdentifier("workoutBar")
        }
    }
}

/// The move's two photos, flipping like a short animation, as big as the room left over allows. Its own view, so the
/// screen's clock doesn't redraw it.
private struct MovePhotos: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let pair: [UIImage]
    var made = false
    /// A set height; nil takes what's left.
    var height: CGFloat?

    var body: some View {
        Group {
            if let height {
                poses.frame(height: height)
            } else {
                ViewThatFits(in: .vertical) {
                    ForEach([200, 160, 120, 90, 70], id: \.self) { poses.frame(height: $0) }
                    Color.clear.frame(height: 0)
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(made ? "AI images of the move" : "Photos of the move")
        .accessibilityIdentifier("movePhotos")
    }

    @ViewBuilder private var poses: some View {
        if reduceMotion {
            HStack(spacing: 8) { photo(pair[0]); photo(pair[1]) }
        } else {
            TimelineView(.periodic(from: Date(timeIntervalSinceReferenceDate: 0), by: 1)) { time in
                let second = Int(time.date.timeIntervalSinceReferenceDate.rounded()) % 2 == 1
                photo(pair[0])
                    .overlay { photo(pair[1]).opacity(second ? 1 : 0) }
                    .animation(.easeInOut(duration: 0.25), value: second)
            }
        }
    }

    private func photo(_ image: UIImage) -> some View {
        Image(uiImage: image).resizable().scaledToFit().clipShape(.rect(cornerRadius: 12))
            .overlay(alignment: .bottomLeading) {
                if made {
                    Text("AI image").font(.caption2.bold()).foregroundStyle(.white)
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .background(.black.opacity(0.6), in: .capsule).padding(6)
                }
            }
    }
}

/// The rest, hold or run countdown.
struct Ring: View {
    let workout: Workout
    let card: Card
    let now: Date
    var size: CGFloat = 230

    var body: some View {
        let left = workout.remaining(at: now) ?? card.plannedSeconds
        let total = max(1, card.kind == .run && !card.isPaced ? card.plannedSeconds : card.plannedSeconds + workout.extraSeconds)
        ZStack {
            Circle().stroke(.white.opacity(0.12), lineWidth: 16)
            Circle()
                .trim(from: 0, to: min(1, left / total))
                .stroke(card.kind == .run ? Color.zone(card.zone) : Color.ember, style: StrokeStyle(lineWidth: 16, lineCap: .round))
                .rotationEffect(.degrees(-90))
            VStack {
                Text(clock(left)).font(.system(size: size * 0.28, weight: .heavy)).monospacedDigit()
                if card.kind == .run {
                    Text(card.onTreadmill ? (card.isPaced || card.isByTime ? "\(mph(card.targetMph ?? 0)) mph" : "\(miles(card.distanceMi ?? 0)) mi") : (card.zone ?? "easy").zoneName)
                        .font(.title3).foregroundStyle(card.onTreadmill ? Color.ash : Color.zone(card.zone))
                }
                if workout.isPaused { Text("Paused").font(.title3.bold()).foregroundStyle(Color.ember) }
            }
        }
        .frame(width: size, height: size)
        .accessibilityElement(children: .combine)
    }
}

extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}

/// "Hold the mic to talk", for the phone's own mic: listens only while pressed.
private struct HoldToTalk: View {
    let voice: VoiceCoach

    var body: some View {
        Label(voice.holding ? "Listening…" : "Hold to talk", systemImage: voice.holding ? "mic.fill" : "mic")
            .font(.title3.bold())
            .frame(maxWidth: .infinity, minHeight: 56)
            .background(voice.holding ? Color.ember : Color.ash.opacity(0.25), in: .rect(cornerRadius: 14))
            .foregroundStyle(voice.holding ? Color.coal : .white)
            .padding(.bottom, 10)
            .onLongPressGesture(minimumDuration: 0, maximumDistance: 60, perform: {}, onPressingChanged: { voice.hold($0) })
            .accessibilityLabel("Hold to talk")
            .accessibilityAddTraits(.isButton)
    }
}

/// Five little bars: does the mic hear anything?
private struct MicLevel: View {
    let level: Float

    var body: some View {
        HStack(spacing: 2) {
            ForEach(0..<5) { i in
                Capsule().frame(width: 3, height: 5 + CGFloat(i) * 2)
                    .foregroundStyle(level > Float(i) * 0.18 + 0.05 ? Color.ember : Color.ash.opacity(0.4))
            }
        }
        .accessibilityHidden(true)
    }
}

/// Its own view, so the Workout screen's clock (four redraws a second) doesn't rebuild the menu while
/// it's open: a menu rebuilt as it opens can stay up and ignore taps.
private struct MoreMenu: View {
    @Binding var tvHelp: Bool
    @Binding var noting: Bool
    @Binding var ending: Bool

    var body: some View {
        Menu {
            Button("Show on an Apple TV", systemImage: "airplayvideo") { tvHelp = true }
            Button("Add a note", systemImage: "note.text") { noting = true }
            Button("End the workout", systemImage: "stop.fill", role: .destructive) { ending = true }
        } label: {
            Image(systemName: "ellipsis.circle").font(.title2)
        }
        .accessibilityLabel("More")
    }
}
