# Home gym coach app: design and training plan

Dec 16, 2026

This is the original design, written for one person. The goals, pace zones, class names and 12-week
program below are examples: everyone in the house has their own, in their settings
(server/README.md, "Working on the code").

## Summary

Build a personal coach for the basement gym: pick a focus and a time (30, 45 or 60 minutes) and get a hybrid session where lifting, short treadmill runs and stretching are one guided flow, run by voice through AirPods, with heart rate from the Apple Watch while Netflix or another app plays on the Apple TV.

What it serves: getting stronger and fitter, around one group class a week and 3 to 5 sessions total.

Design principles:

- **Hands free first.** Every action in a workout can be done by voice; the screen is for glancing, not tapping.
- **Deterministic core, LLM at the edges.** Session building, progression and timing are plain Python rules on Prometheus. Language models only turn loose speech into commands, write coaching lines and answer chat.
- **Home server first.** Everything runs in a container on Prometheus, reached over Tailscale. The only cloud call is an optional LLM for chat and weekly reviews.
- **Works when the server doesn't.** The iPhone keeps today's session and logs locally, then syncs.
- **Your existing rules carry over.** Warm-ups, finishers and intervals go on the treadmill; the Peloton only appears as a full 20, 30 or 45 minute class; the scheduling rules from your weekly workout plan become planner rules.

## What the research says about hybrid sessions

Lifting and cardio in the same 30 to 60 minutes works for strength and fat loss, as long as the heavy lifting comes before hard leg running and the diet does the heavy lifting for fat loss.

| Question | What the evidence says | What the app does with it |
| --- | --- | --- |
| How often and how much to lift | Train each major muscle group at least twice a week; 2 to 3 sets per exercise builds strength; about 10 sets per muscle group per week for size. Machines and free weights work equally well, and going to failure isn't needed ([ACSM 2026 update](https://acsm.org/resistance-training-guidelines-update-2026/?)). | Rotation hits every muscle group twice a week counting a group class. Main lifts get 3 to 4 sets, stopping 1 to 3 reps short of failure. |
| Does cardio hurt strength | Maximal strength and muscle size are mostly not compromised, and the order within a session made no difference ([Lundberg et al. 2022](https://pmc.ncbi.nlm.nih.gov/articles/PMC9474354)). In men, lower-body strength gains were blunted (SMD -0.43) and explosive strength was blunted across groups ([Huiberts et al. 2023](https://pmc.ncbi.nlm.nih.gov/articles/PMC10933151)). Running hurt type I fiber growth where cycling didn't, in a small sample. | Runs inside circuits stay short (0.25 to 0.5 mi). On leg days the heavy squat or hinge comes first and runs are shorter. The Peloton class is the leg-friendly cardio option. |
| Intervals or steady cardio for fat loss | Fat loss was the same for interval and steady training, but intervals took about 9 minutes of work per session against 38 for steady. Exercise alone cut only about 0.2 kg of fat versus controls, so diet drives the scale ([Steele et al. 2021](https://pmc.ncbi.nlm.nih.gov/articles/PMC8619923)). | Intervals fill short sessions; steady cardio fills easy days. The app shows protein and calorie trends from the food log next to training. |
| Protein | Gains in lean mass plateau around 1.6 g of protein per kg of body weight per day (95% CI 1.03 to 2.20) ([Morton et al. 2018](https://pmc.ncbi.nlm.nih.gov/articles/PMC5867436/)). | At 165 lb (75 kg), say, that's 120 g of protein a day, and it matters even more in a calorie deficit. |
| Stretching | Static stretching right before effort cut performance by 3.7% on average, more when held 60 seconds or longer per muscle; with dynamic movement afterwards the effect was negligible ([Behm et al. 2016](https://pubmed.ncbi.nlm.nih.gov/26642915/)). | Dynamic warm-up on the treadmill and floor; held stretches of 30 seconds go at the end of every session. |

Your own pace zones set every run speed. A group class is total body, so the planner counts it as a full-body day that also works your legs.

## Focus rotation and progression

Four focus areas rotate so that, with a group class counted as a full-body session, every muscle group is trained twice a week; core and a treadmill run are part of every session.

| Focus | Strength slots | Circuit slots | Cardio baked in |
| --- | --- | --- | --- |
| Upper (push and pull) | Horizontal push, vertical pull, row | Vertical push, shoulder or arm accessory, core | 0.5 mi runs at moderate pace between rounds |
| Lower | Squat, hinge | Single leg, glute, anti-rotation core | 0.25 mi runs at moderate pace, after the heavy work |
| Full body | Horizontal push, squat, row | Carry, vertical push, rotation core | Hard or sprint interval block |
| Core and conditioning | None heavy | Anti-extension, side, rotation, carry | Longest easy run, a moderate tempo block, or a Peloton class instead |

### Variety: same muscles, different moves

Each focus is a set of movement slots, and the app fills every slot from a pool of moves your gym supports, so the same muscles get trained without the same workout twice in a row.

| Slot | Moves in your gym |
| --- | --- |
| Horizontal push | Smith bench, PowerBlock bench, PowerBlock incline press, Smith incline press, FT2 cable chest press, feet-up push-up |
| Vertical pull | Wide-grip pulldown, close-grip pulldown, neutral-grip pulldown, single-arm cable pulldown, straight-arm cable pulldown |
| Row | Seated cable row, single-arm PowerBlock row, chest-supported row on the incline bench, Smith inverted row, single-arm cable row |
| Vertical push | Seated PowerBlock press, standing PowerBlock press, Smith overhead press, half-kneeling single-arm press, Arnold press |
| Shoulder or arm accessory | Face pull, cable lateral raise, PowerBlock lateral raise, PowerBlock curl, cable triceps pushdown, overhead cable extension |
| Squat | Smith squat, goblet squat, PowerBlock front squat, heel-elevated goblet squat, Smith split squat |
| Hinge | PowerBlock Romanian deadlift, Smith Romanian deadlift, cable pull-through, single-leg PowerBlock Romanian deadlift |
| Single leg | Reverse lunge, walking lunge, Bulgarian split squat on the bench, step-up onto the bench, lateral lunge |
| Glute | PowerBlock hip thrust on the bench, Smith hip thrust, glute bridge, cable kickback |
| Core | Crunch, cable crunch, dead bug, plank, hollow hold, Pallof press, side plank, cable woodchop, half-kneeling cable lift |
| Carry | Farmer carry, suitcase carry, front-rack carry |

1. **Every move changes, main lifts too.** Nothing comes back within 7 days, or within that person's last two sessions, unless its pool runs out; then it's the one done longest ago. Among the rest, a movement pattern the last two sessions didn't have comes first.
2. **Main lifts' slots take turns.** One that was a main lift in the last two sessions gives its place to its stand-in: a chest press to an overhead press, a pulldown to a row, a squat to a hinge or a lunge. The one it replaced moves to the circuit when the two change places, so the focus still trains all its muscles (`variety.py`).
3. **Each move keeps its own weight history,** so a Smith bench and a PowerBlock bench progress separately, and a lift picks up where it left off when it comes back. Main lifts used to be held for two weeks so that weights climbed in plain sight. Changing them is a choice for variety over that: a review found planned, moderate variation can help strength and muscle growth, while very frequent changes may hold them back (Kassiano 2022), and a 2024 trial found constant and varied routines gave about the same gains.
4. **Stations stay close.** A circuit uses at most two stations plus the treadmill, so you aren't crossing the basement between moves.
5. **What you ask for wins.** A focus, a lift, an area, a layout, a limit or a speed you name is built as asked, even if you did it yesterday; only what you leave open is varied.
6. **Each person's own history.** One person's sessions never change another's, though they share a gym.
7. **You steer it.** "Swap this" picks another move from the same slot, and you can favorite a move to see it more often or ban one you don't like.

### Your run pace zones

Every treadmill segment uses one of your zones, and the run formats rotate through the week the same way the lifts do. These are the ones a new person starts with.

| Zone | Speed | Where the app uses it |
| --- | --- | --- |
| Walk | 3.0 to 3.4 mph | Recovery between intervals, incline walks, the cool-down |
| Easy | 4.2 to 5.0 mph | Warm-up jog, longer steady runs |
| Moderate | 5.2 to 5.8 mph | Runs inside circuits (0.25 to 0.5 mi), tempo blocks |
| Hard | 6.4 to 7.0 mph | Intervals of 30 seconds to 2 minutes, 0.25 mi repeats |
| Very hard or sprint | 7.5 to 8.5 mph | 15 to 30 second sprints with a full walk recovery |

Sprints come at most once a week and never the day before a group class. Hard and sprint work starts in phase 2 and phase 3, as the roadmap below shows.

### How a session is built

Every session has the same five parts; time decides how big each part is.

| Part | 30 min | 45 min | 60 min |
| --- | --- | --- | --- |
| Warm-up: treadmill walk to jog, then dynamic moves for the day's focus | 4 | 5 | 6 |
| Strength block: main lift paired with a core move during rest | 0 | 18 | 30 |
| Hybrid circuit: 2 to 3 lifts plus a treadmill run, repeated | 20 | 14 | 12 |
| Finisher: treadmill intervals, optional | 0 | 2 | 6 |
| Cool-down and held stretches for the muscles worked | 6 | 6 | 6 |

When time runs short the app cuts in this order: finisher, then circuit rounds, then strength sets. The warm-up and stretches shrink to 3 minutes but are never dropped.

### Warm-ups and cool-downs

`server/app/planner/edges.py` builds both, for every session except the short ones, which share its parts. A workout saved
from Claude gets the same ones: Claude picks the focus, time and place, and never writes its own.

**Warm-up**, in this order:

1. **Treadmill:** a one-minute walk, then one of three openers in turn: an easy jog, an incline walk at the person's own grade,
   or a jog that builds to their moderate pace. Speeds are the person's own zones, at the low end.
2. **Two to four moving stretches** by length, from the pool for the focus (upper, lower, full body, core). An upper day
   always has one light cable move for the shoulder blades; core days with runs also get one that gets the legs ready to run.
3. **A light ramp set of the first lift:** about half the working weight, 8 reps, or 5 a side. No clock. It isn't logged, so
   it never changes the next weights. Core days have no first lift, so no ramp set.

**Cool-down:** a walk at 3.0 mph, or slower if their walk is, then held stretches for the muscles trained: a minute each,
30 seconds a side, or 60 for a stretch of both sides at once. Four muscles, or two in a 20-minute session. Minutes left over
go to more stretches.

- **Strength moves have no clock.** Lifts are sets of reps you log. Warm-up moves close to strength work (push-ups, squats,
  light cable and dumbbell moves) are reps too: tap Done when you've done them. Only holds, runs, rests and moving stretches are timed.
- **A timed move gets the time its reps take:** reps times the seconds one good rep takes (`TIMED_REPS`), for each side. Five
  of the world's greatest stretch is 30 seconds a side.
- **Time to change:** 10 seconds to get into each timed warm-up or cool-down move and 5 to change sides, on the clock and
  counted in the session's length. The phone adds them (`Card.swift`); the move is introduced then, not while you're doing it.
- **Never the same stretch twice in a row.**

- **No repeats:** a focus doesn't get the same moves, opener or stretches twice running; each pick is the one done longest ago.
- **Every step says** its seconds or reps, its speed and grade on the treadmill, its side, and how it should feel; stretches
  add how to breathe.
- **No bike** in a warm-up or cool-down at home. A hotel with only a bike uses it.
- **A move needs a picture** to be picked. Those waiting for one are `active: false` in `shared/exercises.yaml`.


### Planner rules

1. **Pick the focus.** Leave out the last two sessions' focuses and any that works the muscles the last session worked, read off the moves that were done; when that leaves nothing, the closest to it. Of the rest, recommend the one trained longest ago, counting a group class as full body. So a rest day for the legs, a sore muscle or a limit doesn't end in the same focus every time. You can override with one tap or by saying it.
2. **Respect recovery.** Keep the plan page rules: 48 hours between Lower and another leg-heavy session (a group class counts as one), no intervals the day before a group class, no more than two hard days in a row, one full rest day a week.
3. **Fill the slots.** For each slot in the focus, pick a move from its pool by the variety rules above, skipping anything you did in the last 7 days or the last two sessions.
4. **Pick the weights.** Double progression per move: each exercise has a rep range; when every set hits the top with about 2 reps in reserve, the next session adds 5 lb on lower-body lifts and 2.5 to 5 lb on upper-body lifts.
5. **Pick the run pace.** Each run segment gets one of your zones. The app starts at the low end of the zone and moves 0.1 to 0.2 mph inside it: if heart rate stays in heart-rate zone 5 for two segments in a row it offers slower, and if it stays in heart-rate zone 3 on a hard segment it offers faster. It never leaves your pace zone without asking.
6. **Read the morning.** When readiness is low, a standard session becomes the easier one: fewer sets and no intervals, same weights. It says why, and you can turn it off for the day. See "Readiness and trends from Apple Health".
7. **Peloton is a whole class.** On a cardio day the app can suggest a 20, 30 or 45 minute Peloton class, never a Peloton warm-up or finisher.

### Short sessions

Two sessions on Today that don't need a plan: **Quick 10**, a ten-minute workout, and **Stretch 5**, five minutes of
stretching. `server/app/planner/short.py` builds them.

**Exact by construction.** Every step has its own seconds: each set, each side of a stretch, and each change between
moves. They add up to exactly 10:00 or 5:00, and the phone runs every one by the clock. Finish a set early and the time
left goes to the rest after it. If the clock runs out first, the reps can still be logged during the rest. Skip, "30 more seconds" and Pause
change the length; nothing else does.

| Quick 10 | Time | What |
| --- | --- | --- |
| Warm-up | 2:00 | Three moving stretches and a light ramp set of the first move. No held stretches, which can take a little off strength just after ([Behm 2016](https://pubmed.ncbi.nlm.nih.gov/26642915/)) |
| Main: pairs | 7:00 | Two pairs of compound lifts, two sets each, 8 to 12 reps, stopping with 2 left |
| Main: bursts | 7:00 | Three 20-second bursts, very hard, 1:40 easy between. Treadmill or bike at the person's own sprint and easy paces, the speed called 10 seconds early; or squat jumps, thrusters, burpees and skaters |
| Main: circuit | 7:00 | Four moves, 40 seconds on and 20 off, then the first three again |
| Cool-down | 1:00 | A walk, then one stretch |

- **Which main part:** from the goals. Strength: pairs. Endurance: bursts. Burning calories, all three or none: the
  circuit. Bursts give way to the circuit the day before a class or within 7 days of a sprint. Any can be picked.
- **Why pairs:** supersets roughly halve the time for the same volume, and 6 to 15 reps with warm-up sets of the lift
  itself are enough when time is short ([Iversen 2021](https://pmc.ncbi.nlm.nih.gov/articles/PMC8449772/)). That
  review asks for at least 4 sets a muscle a week: two Quick 10s cover much of it, one doesn't.
- **Why 3 × 20 seconds:** in [Gillen 2016](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0154075),
  three all-out 20-second cycle sprints in a 10-minute session, three times a week for 12 weeks, raised fitness (VO2peak)
  19%, the same as 45 minutes of moderate cycling. That was 27 inactive men on bikes going all out; here it's "very
  hard", about 85% of max heart rate when Settings has one, so expect less certainty, not the same number.
- **Legs that need rest** get an upper-body version, and the app says so.

| Stretch 5 | What | Offered by itself |
| --- | --- | --- |
| Before (primer) | Six moving stretches, 40 seconds each | With a workout built in the last 3 hours and not started |
| After (cool-down) | Four muscles, about a minute each: 30 seconds a side, or one hold for both | Within 3 hours of a workout, or on a class day |
| Desk (reset) | Standing or in a chair, no equipment: four stretches and two active moves | Otherwise |

- **60 seconds a muscle** after training follows the ACSM position stand: 60 seconds in total per stretch, two or
  more days a week ([Garber 2011](https://digitalcommons.uri.edu/kinesiology_facpubs/137)). The muscles are those trained that day.
- **The desk reset is for energy, not output.** A [2022 review of breaks of 10 minutes or less](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0272460)
  found a small lift in vigor and a small drop in fatigue, and no clear effect on performance overall.
- **Cues** have three parts: how to set up, what to feel, how to breathe. The first is said while getting ready.
- **Moves rotate:** each pick is the one done longest ago, so two in a row differ. Every kind has three or more choices for each body region.
- **What counts:** a stretch isn't training, isn't reviewed by the coach and changes no weights. Quick 10 is logged,
  reviewed and used for weights like any other, but isn't a hard day; its sprints do count toward one sprint day a week.

### A structure you ask for

Through Claude (the MCP server's `build_workout`) you can ask for a shape, such as "upper strength and a steady 2.5 miles, no circuit or finisher". `server/app/planner/structure.py` builds it from fields, not from prose: the length (5 to 120 minutes), the run's kind and miles, which blocks to have or leave out (strength, circuit, finisher, incline walk), what the main lifts work, and lifts by name. What isn't said stays as usual. Under 20 minutes the warm-up and cool-down are shorter (about 1½ minutes and 1 minute under 10 minutes, 2 and 1½ under 15, 2½ and 2 under 20), with fewer moves and one stretch; under 6 minutes there are none, and it's all work. A short session drops what doesn't fit: the circuit's runs between moves unless they were asked for, a strength block nobody asked for when they asked for a run, and the last picked circuit moves (never fewer than two, never one they named). Past about 105 minutes the blocks top out (5 sets a lift, the most rounds), so some shapes come to less, and it says so. 120 is the most: anything longer is more likely a slip than a plan.

- **Left out means left out.** A block you didn't want never comes back to fill time; the lifts get more sets or company instead.
- **The run goes in first.** Steady is one continuous run at the easy pace (moderate on a harder day), after the lifting. Intervals are a minute hard and a minute walking. Miles for circuit runs are split between its rounds.
- **Too much for the time:** the warm-up and cool-down shrink to their shortest, then the run is cut to the quarter mile that fits, and it says how long the whole run would take. Without a treadmill it's the same time on the bike; without either, no run.
- **The rules still hold:** recovery, bans, the equipment at that place and the weights. Intervals the day before a class become a steady run.
- **What's said comes from the plan.** The description is written from the finished plan, never from the request or the coach's words. The plan is then checked against the request, and everything missing is listed with the reason: in Claude, and as a note on the plan in the app.

### Limits

An injury, or just not today: `build_workout` takes what someone can't or won't do, and `server/app/planner/limits.py` keeps it out. Limits win over everything else that's asked, and over the coach.

- **Left out before anything is picked.** The moves come out of the library itself, so the warm-up, strength, circuit, cool-down and swaps can't use them. The finished plan is then checked step by step, and one that breaks a limit is refused, not shown.
- **No running** means no jog in the warm-up either: treadmill cardio becomes walking, and the bike stays. Asking for no run (`run_type` none) does the same. **No jumping** leaves out jumps, hops and quick feet, and running too unless they ask for a run. Without a machine, cardio is marching in place.
- **Seated only** is moves done sitting, lying or kneeling, from a list in the code: a new move isn't seated until it's added there. **Seated** and **upper body only** days are Upper or Core. Seated cardio is on the bike; upper body only has none unless it's asked for.
- **Cardio on the bike** uses it for the warm-up and cool-down as well, at home too. Without a bike there's walking instead, and it says so.
- **Their own words** go to the coach, which turns them into the same limits and a list of moves to avoid. It can add limits, never remove one. Plain phrases are read without the coach too. An injury to a foot, ankle, knee, leg or hip leaves out running and jumping unless they ask for a run, whoever reads it.
- **Exact speeds.** A running speed they name is used for every run, and a walking speed for every walk, whatever their usual pace zones. The warm-up jog is never faster than the run.
- **One person, one workout.** Nothing is stored as a setting, so nobody else's workouts change, and neither does their own next one.

### Travel mode

Away from home the same planner builds the session from what the hotel has.

- **Equipment profiles.** Home is a saved profile, `home`, shared by the household: what the gym has, by name and as a checklist, with the exact weights its dumbbells make. Only the household's owner can change it. Travel profiles are the same kind of checklist of generic kit: dumbbells with their range and step (say 5 to 50 lb by 5), a cable machine, a Smith machine, a treadmill, a bike, a flat or adjustable bench, bands, TRX or other suspension straps. Bodyweight is always there. Each catalog move maps to the kit it needs (PowerBlock moves need any dumbbells, FT2 cable and lat-bar moves a cable machine, Smith moves a Smith machine), and bodyweight and band moves tagged for travel fill every slot, so even a room-only profile has a move for every muscle group. Home plans never use the travel-only moves.
- **TRX.** Its moves are used only where a profile has `trx` ticked, at home or away; a gym nobody has described doesn't count as having it. They share slots and patterns with the rest (a TRX row is a row), so they take turns with the other moves under the same variety rules, and the straps count as one of a circuit's two stations, which a circuit that uses them plans ahead for. There's no weight to add: the feet move instead. The light ones, such as the TRX squat, aren't main lifts where something else can be. An app from before the checkbox can save a profile without clearing it.
- **Session request.** Pick a profile and a length (20, 30, 45 or 60 minutes). The builder uses only that profile's moves and keeps everything else: the five-part structure, the slot rules, variety, the two-station limit, recovery rules, and a warm-up and cool-down with stretches. Cardio stays in the same zones and times: on the treadmill if there is one, otherwise as bike intervals ("Bike, steady, for 4 minutes") or bodyweight intervals ("High knees and jumping jacks"). PowerBlock moves show as plain dumbbell moves.
- **Quick setup.** Describe the gym in a sentence ("dumbbells 5 to 50, two treadmills, a spin bike, a cable crossover") and the coach maps it to the checklist; the server checks it like any checklist (dumbbell range sanity, known items only) and lists anything it couldn't place, such as kettlebells or an elliptical. Without the coach, or when its answer fails the checks, a keyword reader does the same job. Either way you confirm the checklist before it's saved, and you can always fill the checklist by hand.
- **Progress.** Travel sessions count toward the week: recovery (a hotel leg day still blocks legs for 48 hours), variety, group class spacing, history and reviews all see them. Weights stay apart: a home plan's weights read only home sets, so hotel dumbbells never move home progression, and personal bests compare home with home and each hotel with itself. A travel plan reads that profile's own sets; for a dumbbell move it hasn't done there yet it starts from the home weight, snapped to the hotel's rack and capped at its heaviest pair. Cable weights start blank on a new profile, since stacks differ.

### A 12-week program

Three four-week phases, each ending in a lighter week.

*Diagram: three 4-week phases, each ending with a light week (roadmap · 12 weeks)*

Each phase lowers the reps, raises the load and moves the hardest runs up a pace zone, and every fourth week drops volume by about a third so you end it fresh enough to retest.

## Sample sessions

Three sessions the app might generate in phase 1, built only from your gym; "2 in reserve" means stop with about 2 reps left. Runs use your pace zones, and the next session with the same focus would use different moves.

### Upper, 30 minutes (your example, built out)

1. **Warm-up, 4 min:** treadmill walk 1 min and easy jog, then 5 inchworms, 10 light face pulls on the FT2, and a light ramp set of 8 on the bench press.
2. **Hybrid circuit, 3 rounds, about 20 min:**
   - PowerBlock bench press, 8 to 10 reps, 2 in reserve
   - FT2 lat pulldown, 10 to 12 reps
   - Crunch, 15 reps
   - Treadmill 0.5 mi, moderate, then straight back to the bench
3. **Cool-down, 6 min:** walk, then a minute each: chest stretch, lat stretch holding the FT2 frame, cross-body shoulder stretch, quad stretch.

Total running: 1.5 mi.

The next Upper day hits the same muscles with new moves: Smith incline press, close-grip pulldown, cable crunch, and another 0.5 mi.

### Lower, 45 minutes

1. **Warm-up, 5 min:** treadmill walk 1 min and incline walk, then the world's greatest stretch, 10 leg swings each side, 10 glute bridges, and a light ramp set of 8 on the Smith squat.
2. **Strength block, 18 min:**
   - Smith squat, 4 sets of 6 to 8, 2 in reserve, 2 min rest; dead bug 8 each side during each rest
   - PowerBlock Romanian deadlift, 3 sets of 8 to 10; Pallof press 10 each side during each rest
3. **Hybrid circuit, 2 rounds, 14 min:** reverse lunge 8 each leg, cable pull-through 12, plank 40 seconds, treadmill 0.25 mi, moderate.
4. **Finisher, 2 min:** treadmill incline walk.
5. **Cool-down, 6 min:** walk, then 30 seconds each side: hip flexor stretch, hamstring stretch on the bench, figure-4 glute stretch, quad stretch.

The next Lower day keeps the Smith squat and Romanian deadlift for their second week, and the circuit becomes Bulgarian split squat, PowerBlock hip thrust, side plank and 0.25 mi.

### Full body, 60 minutes (weekend)

1. **Warm-up, 6 min:** treadmill walk, easy jog and 30 seconds at a moderate pace, then 4 moves such as inchworms, T-spine turns and hip hinges, and a light ramp set of 8 on the bench press.
2. **Strength block, 30 min:**
   - Smith bench press 4 sets of 6 to 8, paired with seated cable row 4 sets of 8 to 10
   - PowerBlock goblet squat 3 sets of 10, paired with PowerBlock overhead press 3 sets of 8 to 10
   - PowerBlock farmer carry, 3 trips of about 40 steps
3. **Hybrid circuit, 2 rounds, 12 min:** cable woodchop 10 each side, side plank 30 seconds each side, treadmill 0.25 mi, moderate.
4. **Finisher, 6 min:** 3 rounds of 1 min hard and 1 min walking. In phase 3 this becomes 4 rounds of a 20 second sprint and 70 seconds walking.
5. **Cool-down, 6 min:** walk 1 min, then held stretches for chest, lats, hips and hamstrings.

### A sample week

| Day | Session | Hard day? |
| --- | --- | --- |
| 1 | Upper, 30 min | Yes |
| 2 | Rest or a 30 minute walk | No |
| 3 | Lower, 45 min | Yes |
| 4 | Easy 30 minute Peloton class or incline walk | No |
| 5 | Group class | Yes |
| 6 | Full body, 60 min | Yes |
| 7 | Rest | No |

When a group class lands on another day, the planner reshuffles around it using the plan page's class-day table.

## iPhone experience

The iPhone is the remote and the brain in your pocket: you build the session there in about three taps, then put it on the bench and run the workout by voice.

### Tabs

| Tab | What's on it |
| --- | --- |
| Today | Recommended session (focus, time, why), readiness note from the morning, this week's dots (done, planned, group class) |
| Build | The Peloton-strength-style picker |
| Coach | Chat with the coach, plus voice notes it took during workouts |
| Health | The latest daily numbers from Apple Health, activities from every app, and a chart for each number |
| History | Sessions, lifts over time, run speeds, weight trend, protein |

### Building a session

1. **Where:** a profile picker, Home by default (see "Travel mode" above).
2. **Time:** chips for 20, 30, 45, 60 or Custom.
3. **Focus:** four cards (Upper, Lower, Full body, Core and conditioning), with a Recommended badge on the planner's pick and a one-line reason ("Legs last trained Wednesday").
4. **Tweaks:** run on or off, run distance per round (0.25 or 0.5 mi), base speed, intensity (Easier, Standard, Harder), skip moves you don't want today.
5. **Preview:** the five parts with minutes, every exercise with suggested weight and reps, total run distance, and an expected heart-rate zone mix.
6. **Start:** choose where it runs (iPhone only, or iPhone plus Apple TV) and the Watch app starts with it.

Saying "Give me 45 minutes of legs with short runs" fills the same picker.

**What the iPhone app needs for travel mode** (server side is ready):

- **Profile picker** on the Build screen: `GET /profiles` gives Home first, then saved profiles, each with `name`, `kind`, `cardio` (treadmill, bike or bodyweight, to show what replaces runs) and `coverage` (moves per slot; warn on a 0). Remember the last pick, and reset to Home after a few days back.
- **Send the profile** as `profile` on `POST /plans` and `POST /coach/day`, and offer 20 minutes.
- **Run steps** may carry `mode: "bike"` or `"bodyweight"`, with a zone and seconds but no speed or distance: show a timer and the effort, not a treadmill speed, and log them as run events with distance 0.
- **New profile:** a text box that calls `POST /profiles/describe` and shows the returned checklist (with the `unclear` items listed) for editing, or the empty checklist directly; save with `PUT /profiles/{id}` (a slug the app makes from the name). Edit and delete from Settings (`DELETE /profiles/{id}`).
- **Labels:** say on the summary and in History when a session was on a travel profile.

### During the workout

One screen, readable from the floor:

- **Top:** current part and time left in the session.
- **Center:** the move in large type, set 2 of 3, target reps and weight, and what comes next.
- **Ring:** rest countdown or run countdown ("0.5 mi at 5.5 mph, 2:41 left").
- **Bottom strip:** heart rate, zone color, active calories.
- **Buttons, for when voice isn't handy:** Done set, weight and reps steppers, Swap, Skip, Pause.

A Live Activity shows the same strip on the Lock Screen, so the phone can stay locked on the bench.

### After the workout

A summary card: time, sets and total weight moved, run distance, time in each heart-rate zone, active calories, new bests, and three quick taps (effort 1 to 10, energy 1 to 5, anything sore). It saves to the History tab and to the workout feed this channel reads.

### Apple Watch

A small companion: heart rate, zone, timer, a small countdown of the timed set or rest beside it, a tap to finish a set (sent until the iPhone confirms it, and counted once, only for the move the Watch was showing), and a wrist tap 5 seconds before each rest ends. It runs the heart-rate session (see Heart rate).

## Apple TV and watching shows

Apple TV can't draw a coach over Netflix or other apps, so for the shows you want, the TV stays all show and the iPhone on a stand becomes the coach screen, with the coach's voice in your AirPods.

### What tvOS allows

- A tvOS app can't draw on top of another app such as Netflix or YouTube.
- Picture in picture with custom-drawn content (the way you'd float a live workout panel) works on iPhone but not on Apple TV; an Apple engineer confirmed it is unavailable on tvOS even though the API compiles ([Apple developer forums](https://developer.apple.com/forums/thread/830764)).
- HealthKit isn't available to apps on Apple TV, so the TV gets heart rate from the iPhone through Prometheus.

### Three ways to watch

| Mode | How it works | Coach on screen | Recommendation |
| --- | --- | --- | --- |
| Second screen, any app | Netflix or any app plays on the TV; the iPhone on a stand shows the workout. Prometheus can pause and resume the show on cue with [pyatv](https://pypi.org/project/pyatv/) (open source, MIT) | On the iPhone; the coach's voice in your AirPods | Build this first |
| Coach mode, no show | When nothing is playing, the tvOS app shows the workout full screen and follows the session hub | Full screen on the TV | Build second |
| Your own library | A Jellyfin server on Prometheus plays your own files in the tvOS app, with the workout panel beside the show | Panel beside the show | Optional, later |
| Floating panel over any app | Prometheus renders the panel as a live video stream and the tvOS app shows it as a normal picture-in-picture video | Small floating panel | Unproven; an experiment for later, since Netflix doesn't need it |

### Screens on the TV

- **Coach mode:** full screen when no show is on. Large move name, set and reps, rest or run countdown, heart rate and zone, and the next move. Moves show by name with spoken cues; no demo clips for now.
- **Second screen:** the TV plays only your show. The iPhone on its stand carries the workout and the coach talks in your AirPods; for a longer explanation Prometheus can pause the show and resume it after.
- **Between sessions:** this week's plan and a big "Start" that hands control to the iPhone.

### Sound

The show plays through the soundbar, and the coach talks in your AirPods Pro, which stay connected to the iPhone for your voice commands. In transparency or adaptive mode you hear the show and the coach together. If you'd rather skip the AirPods, the coach can talk through the iPhone's speaker, and Prometheus pauses the show for longer cues, since the app can't turn Netflix down for you.

*Diagram: One session, two screens: the iPhone coaches, the TV stays all show (mock-up · iPhone as coach, Apple TV playing your show)*

The phone is the remote you can talk to: big targets, one move at a time, and a mic that is always listening for a short set of words. The TV stays all show.

## Voice, coaching and chat

Voice runs on the iPhone through the AirPods: on-device speech to text, a fixed command grammar that handles most of what you say instantly, and a language model only for what the grammar can't parse.

### What you can say

| You say | What happens |
| --- | --- |
| "Done" / "Ten at fifty" / "Eight reps, felt easy" | Logs the set (reps, weight, effort) and starts rest |
| "Next" / "Skip" / "Swap this" | Logs the set you're on as shown and goes to the next one, rest over; skips; or offers two swaps for the same muscle with your equipment ("Smith bench or cable press?") |
| "Rest" / "Thirty more seconds" / "Pause" / "Resume" | Controls the timers. "Coach, pause", "next", "resume" and "skip" work while the coach is talking too |
| "Start the run" / "I'm at seven eight" | Starts the run countdown; records the speed you actually set |
| "How am I doing?" | Heart rate, zone, calories so far, minutes left, sets done against plan |
| "What's next?" / "How many left?" | Reads the next move or remaining rounds |
| "Shoulder feels tight" | Notes it, offers a swap, and saves it to the session notes |
| "Make today shorter" | Re-plans the rest of the session to fit, cutting in the planner's order |

### How listening works

1. **Listening window.** While a workout is running the app listens continuously and uses short command phrases, so you don't need a wake word. A spoken prefix ("Coach, ...") is an option if the treadmill noise causes false triggers.
2. **Speech to text.** Apple's on-device SpeechAnalyzer, new in iOS 26, gives fast partial results and finalized text without sending audio anywhere ([WWDC25 session 277](https://developer.apple.com/videos/play/wwdc2025/277/)). Fallback: faster-whisper on Prometheus for clips the phone can't parse.
3. **Grammar first.** A small parser handles the table above in milliseconds.
4. **Model second.** Anything else goes to Apple's on-device Foundation Models with a typed `WorkoutCommand` output, so the model can only return a valid command ([Foundation Models docs](https://developer.apple.com/documentation/foundationmodels.md)). Open questions and chat go to Prometheus.
5. **Confirm out loud.** A short spoken confirmation ("Ten at fifty, logged") plus a tone, so you never need to look.

An AirPods stem press to start or stop listening would be ideal. Apple's press-to-mute hook is documented for calling and communications apps ([WWDC23 session 10233](https://developer.apple.com/videos/play/wwdc2023/10233)), so whether a workout app can use it needs testing.

Siri can also start, pause, resume and end the workout from the Lock Screen through App Intents ([WWDC25 session 322](https://developer.apple.com/videos/play/wwdc2025/322)).

### The coach's voice

- **Cues are templates, not model output:** "Bench press, set two, eight to ten at fifty-five", "Ten seconds", "Run: half a mile at seven point five". Fast, consistent and free.
- **Encouragement and form tips** come from a short list per exercise, varied so they don't repeat.
- **Voice:** Apple's built-in speech on the phone by default; Piper on Prometheus if you want one consistent custom voice.
- **Ducking:** your music or podcast on the iPhone dips under the coach automatically. The voice has an audio session of its own for this: iOS lets other audio back up only when the session that ducked it ends, and the mic's stays active all workout.

### Chat with the coach

The Coach tab is a message thread with the same coach, backed by Prometheus:

- Ask anything ("Why lunges today?", "Plan my week, class is Saturday").
- After each session it sends a two-line recap (the headline of that session's progress review); on Sunday evening, a weekly review.
- Voice notes you speak mid-workout show up here as text.
- It can post to this fitness channel's workout feed so the log here stays current.

Push notifications go through Apple's push service, which needs a server key from your developer account; until then the app shows new messages when opened.

### The AI coach on the server

The coach is a layer on top of the planner, never a replacement for it. It is the only code that calls the Claude API, it is off unless `COACH_ENABLED=true` and a key are set in `server/.env`, and the model is a setting (`COACH_MODEL`, default Claude Opus 5.5). The planned M6 recap is part of it: the recap is the headline of the after-workout review, not a separate feature.

| Job | What the coach does | What the rules still decide |
| --- | --- | --- |
| Shaping the day | You give time, soreness, energy, focus (or "any") and a short note; the coach picks a focus, an intensity and moves from the catalog, by id, with a one-line reason | Every id must be in the catalog, active, not banned or resting, on a slot that focus trains, and compound if it's a main lift. Your named focus wins; without one, or a note, it can't repeat the last sessions' focus or muscles while another is due; no leg-heavy day inside 48 hours; no "harder" on low energy or before a group class. Picks go to the planner as preferences, so the 7-day and last-two-sessions rules, the two-station limit, pattern variety and the time budget still apply, and sets, reps, weights and progression are the rules' |
| Progress review | After each workout and every Sunday evening, it reads the logged numbers (weights, reps, reserve, effort, energy, heart rate, soreness, your notes, body weight, group class and Peloton) and writes a headline, what's improving, what's stalled and what to change. Reviews are stored for the app to show | Nothing; it only writes text, and its suggestions are checked separately |
| Plan suggestions | Up to three per review: add weight, swap a stuck move, or an easier week | Add weight is valid only if double progression already says so, and shows the rules' weight (snapped and capped for the PowerBlocks); accepting it changes nothing. A swap needs the rules to see the move stalled (3 sessions at one weight without topping out) and a replacement from the same slot; accepting rests the move 14 days and prefers the replacement. An easier week is refused within 21 days of the last one; accepting makes standard plans easier for 7 days. Each is checked again when you accept it |

**Fallbacks.** With no key, the coach off, a timeout (`COACH_TIMEOUT_S`, default 25 s), a network or API error, a refusal, or an answer that fails the schema or names mostly unknown moves, the same request gets the plain rules plan or a rules review. Every plan records which path built it (`built_by`: `ai` or `rules`) and why it fell back, and the server log says the same. A failed review never blocks finishing a workout.

**What is sent.** Workout numbers, exercise ids and names, your own short notes and body weight; the weekly review adds weekly averages of resting heart rate, heart rate variability and VO2 max, and shaping the day adds one word, the readiness band. No name, email or device data. Answers come back as JSON against a fixed schema and are validated again on the server.

**Endpoints.** `POST /coach/day` (returns a normal plan), `GET /coach/status`, `GET /coach/reviews`, `POST /coach/reviews/weekly`, `POST /coach/reviews/{id}/suggestions/{n}/accept` or `/dismiss`, `POST /sessions/{id}/recap` (the session review), `POST` and `GET /body-weight`.

## Heart rate, effort and calories

Live heart rate, zones and active calories come from a small Apple Watch app that runs the workout and mirrors it to the iPhone; "stress" is better read from overnight heart rate variability than from mid-workout numbers.

### Where each number comes from

| Number | Source | Live? |
| --- | --- | --- |
| Heart rate | Watch app running a HealthKit workout session, mirrored to the iPhone (watchOS 10 and iOS 17 or later) ([Apple sample: multidevice workout app](https://developer.apple.com/tutorials/data/documentation/healthkit/building-a-multidevice-workout-app.md)) | Yes, every few seconds |
| Heart-rate zone | HealthKit's built-in zones, new in iOS 27 and watchOS 27: your zones from Health settings and a live event each time you change zone ([WWDC26 session 207](https://developer.apple.com/videos/play/wwdc2026/207/?time=8)) | Yes |
| Active calories | Apple's estimate from the workout builder, the same number as your rings | Yes |
| Effort score | Computed on Prometheus: minutes in each zone weighted by zone number (a training-load score), plus your 1 to 10 rating | After the session |
| Readiness | Resting heart rate and heart rate variability from Health: your last 7 days against the 30 days before | When the app opens |
| VO2 max | Apple's estimate from outdoor walks, runs and hikes, read from Health | A few times a month |
| Run distance | Speed you set times time on the belt, since a wrist estimate on a treadmill drifts | Yes |

### Why the Watch app is needed

iPhones have no heart-rate sensor. An iPhone-only workout gets heart rate only from a paired Bluetooth monitor or heart-rate earbuds ([WWDC25 session 322](https://developer.apple.com/videos/play/wwdc2025/322)), so the Watch app is the reliable source. If your AirPods Pro are the third generation, they also record heart rate ([Apple developer forums](https://developer.apple.com/forums/thread/805536)), but whether a third-party app can read it live is unconfirmed.

### How it's used

- **During the session:** zone color on every screen; "How am I doing?" answers from it; run speed suggestions follow it (Planner rule 5).
- **Across sessions:** weekly training load, so a heavy class week leads to a lighter day after it.
- **Calories:** shown, but treated as rough. Apple's estimate for strength work is less certain than for running, so the fat-loss view leans on the weight trend and the food log, not burned calories.
- **Stress:** mid-workout heart rate shows effort, not stress. Readiness is the stress signal. It makes a standard day easier when it's low; you can overrule it.

One workout record per session, typed as functional strength training, with each part marked as a segment, keeps your Activity rings and Health history correct.

### Readiness and trends from Apple Health

The app reads three numbers your Watch already puts in Apple Health: resting heart rate, heart rate variability (HRV, Apple's SDNN) and VO2 max. The first two say how recovered you are, and can make today's session easier. All three are kept over time, so you can see whether you're getting fitter.

**Asking.** Nothing is read until you tap Connect on the Today card, which says what is read, where it goes and what it's for. iOS then asks for those three types, read only. Apple Health belongs to the phone, not to whoever is signed in, so one person per phone is connected: if someone else signs in there, your heart data never goes to their account. Settings shows the connection and stops it. iOS never tells an app that reading was refused; it looks the same as having no data, and the app says so.

**Syncing.** One number per day and type, the day's average, in the phone's time zone.

- The first time, the whole history, for all three types: a year at a time, newest first, so readiness works after the first batch. Where it got to is kept after each batch. If the app closes or Prometheus drops out, it carries on from there.
- After that, each time the app opens, it reads the days since the last sync and the 30 before them, and sends only the days that are new or changed. That catches readings that reached Health late, and ones that were deleted.
- The server keeps one row per person, type and day. Sending a day again replaces it, so a repeat never counts twice.
- Sleep is left out. It comes from several sources that overlap and needs rules of its own, it's more personal than the rest, and a bad week's sleep usually shows in these two numbers anyway.

**The rule** (`app/planner/readiness.py`, no model):

| | Recent | Your normal | Off when |
| --- | --- | --- | --- |
| HRV | Average of the last 7 days | Average of the 30 days with readings before those 7 | More than 10% below |
| Resting heart rate | The same | The same | More than 3 bpm above |

- If your own days vary a lot, the line moves out to half their standard deviation.
- One odd reading doesn't count: at least 3 of the last 7 days have to be past the line too.
- **Low:** both are off, or one is off by twice the line. **Fair:** one is off. **Good:** neither.
- It needs readings on 3 of the last 7 days, and on 10 days before that, from the 60 days before. With one of the two numbers it uses that one. "Not enough data yet" is said only when the history really is shorter than that; with enough history and nothing recent, it says there are too few recent readings.
- The reason is one line with the numbers: "HRV is 18% below your normal (41 against 50 ms)".

**What it changes.** Low turns a standard session into an easier one, the same as an easier week does: fewer sets, no intervals, the same weights, and a line in the plan saying why. Fair and good change nothing. No data changes nothing, and never stops a plan. If you pick Easier or Harder yourself, that stays; the AI coach can't pick Harder on a low day. On a low day Build has a switch to plan as normal. The focus, the weights and the ten-minute sessions aren't touched. It's a training rule, not medical advice.

**Where it shows.** Today has the band and the reason above Start. The Health tab has a chart for each number: by day up to three months, by week beyond that. The weekly review gets weekly averages and how they moved over the last eight weeks. Claude gets them through the MCP server: `get_readiness` is new, and the week summary includes them.

**Where the data goes.** It's kept in the database on Prometheus, in `heart_days`, so it's in the nightly backups and their encrypted off-site copies. It leaves Prometheus in two other ways:

- The AI coach: weekly averages in the weekly review, and the band when it shapes a day. With the coach off, nothing.
- The MCP server: whatever Claude, or another AI app you connected, asks for with your sign-in.

**Endpoints.** `POST /heart/days` (a batch of days), `GET /heart/readiness`, `GET /heart/trends`.

### Activities and daily numbers

The Health tab shows workouts from every app that saves to Apple Health (Strava, Apple's Workout app and so on) beside Forge Lab's own, and eleven daily numbers: the three above, average and highest heart rate, breathing rate, steps, active calories, exercise minutes, walking and running distance, and weight. They're for looking at. Only the first three count for readiness, the plan or the coach, and an activity in another app doesn't change the next day's session yet.

- **Asking.** It's the same connection. Someone who connected earlier is asked again for the new types, from the Health tab; until then the app reads only the first three, because reading a type iOS hasn't asked about is an error.
- **Daily numbers** sync like the first three, in the same table. Steps, calories, minutes and distance are the day's total, with iOS counting a phone and a Watch worn together once. By week a total is the average day, leaving out today, and the highest heart rate is the week's highest.
- **In the background.** iOS starts the app when Apple Health has something new: right away for a workout, about hourly for the numbers, when it sees fit. Several types change at once, so they're read together, numbers at most every ten minutes, and only the latest days: the years before wait until the app is open. A locked phone's Health data can't be read; what's missed goes with the next sync. A workout under way comes first. A workout the app was closed in the middle of stays silent until the app is on screen.
- **Activities** keep their type, app, times, distance, calories, and average and highest heart rate. Not their route, and not the heart rate by the minute: the phone reads that itself when you open one. HealthKit gives what was added or deleted since the last time, so an old workout that turns up late is sent too.
- **Once each.** Forge Lab's own session is in Apple Health as well. That copy is marked as ours, matched to the session by when it was, and only fills in what the session doesn't know. The copy of a session you deleted here still shows, as long as it's in Apple Health. Two other apps that recorded the same workout stay two: nothing says for sure that they're one.
- **Classes logged by hand** stay in History. They aren't activities, so one that's also in Apple Health isn't listed twice.
- **Sleep** isn't read.
- **Where it goes:** as above, except that the AI coach gets none of it. The MCP server has `list_activities` and `get_health_stats`, both read only.

`POST /activities`, `GET /activities`, `GET /heart/daily`.

## Architecture

Three native SwiftUI apps (iPhone, Watch, Apple TV) talk to one Docker Compose stack on Prometheus over Tailscale; the planner and session state live on Prometheus, and the iPhone carries a copy of today's session so a server outage never stops a workout.

*Diagram: The planner runs on Prometheus; the iPhone keeps a copy of today's session (architecture · 4 devices, 8 services on Prometheus)*

The iPhone talks to the api service, the Watch reaches Prometheus only through the iPhone, the Apple TV follows the session hub when no show is on, Prometheus can pause and resume the show on it, and the coach is the only part that may call out to the Claude API.

### On Prometheus (Docker Compose, Python)

| Service | Job | Notes |
| --- | --- | --- |
| api | FastAPI: plans, logs, history, chat | Your stack; one image |
| planner | Builds sessions from focus, time and history; fills each slot from its exercise pool; applies progression, pace zones and recovery rules | Plain Python, unit tested; no model |
| session hub | WebSocket that keeps iPhone, Watch data and Apple TV on the same live state | Part of api |
| db | Postgres: exercises, sessions, sets, heart-rate summaries, chat | Nightly backup |
| coach | Shapes the day, writes session and weekly progress reviews (the session review's headline is the recap), suggests plan changes the rules check; later, chat answers | Part of api for now (`app/coach/`); calls the Claude API only when turned on, else the rules answer. A small local model through Ollama stays an option to try for recaps |
| speech | faster-whisper fallback and optional Piper voice | Optional |
| media | Jellyfin for your own library | Optional, later; shares the home media hub |
| tv | pyatv: pause and resume Netflix or any app on the Apple TV | Phase 3 |
| feed | Writes finished workouts to the workout CSV this channel reads, alongside the Open Wearables setup already planned on the same box | Reuses that plan |

### What Prometheus can run

Prometheus is your GMKtec M7 Ultra mini PC (you confirmed it on Dec 16): an AMD Ryzen 7 PRO 6850U with 8 cores, 32 GB of RAM and no dedicated GPU, only the built-in Radeon 680M.

- **Light services:** api, planner, Postgres, session hub, feed and pyatv barely load it.
- **Speech:** faster-whisper's small model on the CPU is quick enough for the odd clip the phone can't parse, and Piper's voice needs no GPU.
- **Coach:** a small model like the Gemma 4 E4B on the server can write recaps on the CPU, but chat answers would take several seconds, so chat and weekly reviews call the Claude API, with the local model as a setting you can try.
- **Video:** if you add Jellyfin later, keep files in formats the Apple TV plays directly, since converting video on the fly is heavy on this CPU.

### Network

- Reach everything at one tailnet HTTPS name with `tailscale serve`; never Tailscale Funnel, so nothing is on the public internet.
- iPhone and Apple TV run the Tailscale app; Watch data reaches Prometheus through the iPhone.
- Auth: Sign in with Apple, then a session token per phone, stored in the Keychain; the server rejects anything else.

### What runs on device

| Device | Runs locally |
| --- | --- |
| iPhone | Today's session, timers, speech to text, command grammar, on-device model for loose commands, coach voice, set logging, Live Activity; syncs when it can |
| Watch | Workout session, heart rate, calories, zones, haptics |
| Apple TV | Coach screen when no show is on; follows the session hub |

### Where LLMs are used, and where they aren't

| Job | Engine |
| --- | --- |
| Building the session, weights, sets, progression, run speeds, readiness | Planner rules, no model |
| Shaping the day (focus and moves), progress reviews, plan suggestions | Claude API through the coach, checked by the planner rules; rules alone when it's off or fails |
| Spoken cues and counts | Templates, no model |
| Parsing loose speech into a command | Apple on-device model, typed output |
| Chat | Prometheus coach service (later) |

### How it connects to what you have

- **Your weekly workout plan:** its rules become planner rules; Strength A and B become seed templates.
- **Open Wearables on Prometheus:** not used for readiness after all. The app reads Apple Health itself, so it works for each person in the household with nothing else to run.
- **The workout, food and mood log page:** the app's feed keeps workouts flowing into this channel; food and protein stay on that page, and the app's History tab can show the protein trend once the page exports it.

## Build plan

Start with three quick tests of the riskiest assumptions, then build in five phases, each one usable in the gym on its own.

| Phase | What you build | Done when |
| --- | --- | --- |
| 0. Three tests | (1) Watch workout mirrored to iPhone with live heart rate. (2) SpeechAnalyzer through AirPods with the treadmill running. (3) pyatv on Prometheus pausing and resuming Netflix on the Apple TV, with the soundbar on and the coach heard through AirPods Pro in transparency mode | You know which of the three hold up; the audio setup is chosen |
| 1. iPhone and planner | Docker stack (api, planner, db), exercise library for your equipment, Build screen, in-workout screen, button logging, template voice cues | You finish a 30-minute Upper session guided only by the phone |
| 2. Voice and Watch | Voice grammar, on-device model for loose commands, Watch app with heart rate, zones and calories, Live Activity, summary card | You finish a session without touching the phone |
| 3. Apple TV | tvOS Coach mode on the session hub for sessions without a show, plus pyatv pause and resume of Netflix on cue | You watch a Netflix episode through a 45-minute session |
| 4. Coach | Server side built early (see "The AI coach on the server"): day shaping, session and weekly reviews with checked suggestions, body weight log. Still to do: Chat tab, readiness check from Open Wearables data, feed to this channel | The Sunday review plans your next week around your class |
| 5. Extras | Jellyfin for your own library, push notifications, the floating panel experiment | As wanted |

Install on your own devices from Xcode with your developer account, or through TestFlight. No App Store review is needed for personal use.

## Sources

Training

- [ACSM: resistance training guidelines update, 2026](https://acsm.org/resistance-training-guidelines-update-2026/?) (overview of 137 reviews, Medicine and Science in Sports and Exercise)
- [Lundberg, Feuerbacher, Sünkeler, Schumann 2022, concurrent training and muscle fiber growth](https://pmc.ncbi.nlm.nih.gov/articles/PMC9474354), Sports Medicine
- [Huiberts, Wüst, van der Zwaard 2023, concurrent training by sex and training status](https://pmc.ncbi.nlm.nih.gov/articles/PMC10933151), Sports Medicine
- [Steele et al. 2021, interval versus moderate continuous training and body composition](https://pmc.ncbi.nlm.nih.gov/articles/PMC8619923), Sports
- [Morton et al. 2018, protein and resistance training gains](https://pmc.ncbi.nlm.nih.gov/articles/PMC5867436/), British Journal of Sports Medicine
- [Behm et al. 2016, acute effects of stretching](https://pubmed.ncbi.nlm.nih.gov/26642915/), Applied Physiology, Nutrition, and Metabolism
- [Gillen et al. 2016, twelve weeks of sprint interval training](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0154075), PLoS ONE
- [Iversen et al. 2021, no time to lift?](https://pmc.ncbi.nlm.nih.gov/articles/PMC8449772/), Sports Medicine
- [Garber et al. 2011, ACSM position stand on quantity and quality of exercise](https://digitalcommons.uri.edu/kinesiology_facpubs/137), Medicine and Science in Sports and Exercise
- [Albulescu et al. 2022, micro-breaks, a review and meta-analysis](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0272460), PLoS ONE
- [Kassiano et al. 2022, does varying resistance exercises promote superior hypertrophy and strength?](https://pubmed.ncbi.nlm.nih.gov/35438660/), Journal of Strength and Conditioning Research
- [Kassiano et al. 2024, constant versus systematically varied exercises](https://ro.ecu.edu.au/ecuworks2022-2026/4912), Research Quarterly for Exercise and Sport

Apple platforms and tools

- [WWDC25 session 322: track workouts with HealthKit on iOS and iPadOS](https://developer.apple.com/videos/play/wwdc2025/322)
- [Apple sample: building a multidevice workout app](https://developer.apple.com/tutorials/data/documentation/healthkit/building-a-multidevice-workout-app.md)
- [WWDC26 session 207: HealthKit workout zones](https://developer.apple.com/videos/play/wwdc2026/207/?time=8)
- [WWDC25 session 277: SpeechAnalyzer](https://developer.apple.com/videos/play/wwdc2025/277/)
- [Foundation Models framework documentation](https://developer.apple.com/documentation/foundationmodels.md)
- [WWDC23 session 10233: AirPods audio and press to mute](https://developer.apple.com/videos/play/wwdc2023/10233)
- [Apple developer forums: picture in picture with custom content on tvOS](https://developer.apple.com/forums/thread/830764)
- [Apple developer forums: AirPods Pro 3 heart rate data](https://developer.apple.com/forums/thread/805536)
- [Apple support: using Apple Fitness+](https://support.apple.com/108761)
- [pyatv on PyPI](https://pypi.org/project/pyatv/)
