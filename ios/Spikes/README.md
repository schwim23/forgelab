# M0 spike tests (throwaway)

Three tests from docs/PLAN.md, M0, in one small iPhone app with a Watch app. This code gets thrown away;
only the results matter. Each test writes a log you send back from its tab ("Send the log").

## Once: put it on your phone and Watch

1. You need an iPhone on iOS 26+, an Apple Watch on watchOS 26+ paired to it, and Developer Mode on both
   (Settings, Privacy & Security, Developer Mode).
2. `Team.xcconfig` next to this file holds your team (git-ignored). If it's missing, create it:
   `DEVELOPMENT_TEAM = <your team ID>`.
3. `cd ios/Spikes && xcodegen && open Spikes.xcodeproj` (or just open it; the project is committed).
4. Pick the **Spikes** scheme and your iPhone, then Run. Automatic signing creates the two app IDs
   (`com.schwim23.forgelab.spikes` and `.watchkitapp`) with HealthKit the first time. The Watch app installs with it;
   if not, open the Watch app on the phone and install Spikes there.
5. On the phone, tab 1, tap **Allow Health access** and allow everything. Open Spikes on the Watch once and allow it too.

## Test 1: heart rate on the phone (20 minutes)

Pass: an update reaches the phone at least every 5 seconds for 20 minutes.

1. Tab **1 Heart rate**, **Clear the log**.
2. Tap **Start the workout on the Watch** (or Start on the Watch). The phone shows "Mirroring", then heart rate,
   calories, the time of each update and the gap.
3. Train or walk for 20 minutes or more. Lock the phone part of the time, if you like.
4. Tap **Stop the workout** (or End on the Watch). It's saved to Health as Functional Strength Training.

**Send back:** the log (`1-heart-rate.txt`; its last line has the summary: updates, longest gap, % within 5 s), and
whether the workout shows in the Fitness app.

## Test 2: commands through AirPods on the treadmill

Pass: 18 or more of the 20 commands come out right at 7.5 mph.

1. Connect the AirPods Pro **before** starting. Tab **2 Speech**, **Clear the log**.
2. Tap **Start listening**. "Mic" should name your AirPods (BluetoothHFP). If it says iPhone Microphone, stop,
   reconnect the AirPods and start again. The first start may download the speech model.
3. Run at 7.5 mph with Netflix on as usual and say the 20 commands listed on the screen, in order, a few seconds apart.
4. Tap **Stop listening**.

**Send back:** the log (`2-speech.txt`) and, if any command came out wrong or didn't appear, which ones. A screenshot of
the Heard list works too.

## Test 3: listening and speaking with the phone locked (62 minutes)

Pass: the locked phone still hears "Next" after 60 minutes.

1. AirPods in and connected. Tab **3 Locked**, **Clear the log**, then **Start the 60-minute test**.
2. Lock the phone. Every 5 minutes you hear "Next is ready" (12 times): say "Next" each time.
3. After about 62 minutes it stops by itself. Unlock and look at the summary line.

**Send back:** the log (`3-locked.txt`; the SUMMARY line says cues spoken, cues answered, and whether the last cue was
heard), and anything odd: a cue you didn't hear, music that stayed ducked, the app having closed.

## Where to send it

Put the three logs and notes into `docs/M0-results.md` (prompt 4 reads it), or just send them to me and I'll write it.
The logs are also in the Files app, On My iPhone, Spikes.
