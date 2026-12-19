# Spikes: the first test app

A small iPhone and Watch app from before Forge Lab was built. It answered three questions: does heart rate
reach the phone reliably, can speech be recognized over a treadmill, and does listening survive an hour with
the phone locked? Nothing in Forge Lab uses it, and it can be deleted.

To run it, put `DEVELOPMENT_TEAM = <your team ID>` in `ios/Spikes/Team.xcconfig` (git-ignored), open
`Spikes.xcodeproj` and run the **Spikes** scheme on an iPhone with a paired Watch. Each of its three tabs is
one test and can send its log. What each test had to pass is in [docs/PLAN.md](../../docs/PLAN.md), under M0.
