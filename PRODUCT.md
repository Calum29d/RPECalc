# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

One user: the lifter who built it. A powerlifter training the squat, bench press and deadlift, using RPECalc on their own phone in the gym between sets. Hands may be chalky, rest periods are short, and attention is on the next set, not the app. There are no other users, accounts or sharing.

## Product Purpose

RPECalc is a personal training tool. A sensor on the barbell measures how the bar moves, and a model trained on this lifter's own sets predicts their **Rate of Perceived Exertion (RPE)**, a 1–10 rating of how hard a set felt.

Success means **accurate RPE**: the predicted RPE is close to what the lifter reports for the same set. Fast logging and long-term trends matter, but they serve that goal. The project also asks a research question: can a personalised model accurately predict a powerlifter's reported RPE from barbell-mounted inertial sensor data?

## Positioning

RPE is subjective: two lifters moving the bar at the same speed can report different RPEs. Instead of a universal velocity-to-RPE formula, RPECalc learns one lifter's own relationship between bar movement and reported effort. Predictions are estimates, not measurements, and must always be presented that way.

## Operating Context

- **Hardware:** a Raspberry Pi Zero 2 W on a Waveshare UPS HAT (C) battery, with an MPU6050 accelerometer and gyroscope, in a case strapped to the bar.
- **Offline:** the Pi serves the dashboard over its own local Wi-Fi. There is no internet in the gym, so everything the dashboard needs (fonts, scripts) is served by the Pi.
- **A set:** choose the lift, enter weight (kg) and reps, tap Start recording, film the set with the phone's own camera app, return and tap Stop, then review that set's results.
- **Video stays on the phone.** The Pi stores only sensor data. Videos are never uploaded, because of storage limits.
- **Power:** the Pi must be shut down from the dashboard before the battery is switched off.
- **Development:** code is written and tested on a PC, pushed to GitHub, then pulled onto the Pi. Only code that runs on the Pi goes to GitHub.

## Capabilities and Constraints

**Built:**
- Mobile-only dashboard: lift choice, Pi battery level, safe shutdown, and Past lifts tabs (empty for now).
- Set recording at 100 Hz on the Pi, saved as CSV with the lift, weight and reps.
- After each set: rate your own RPE, correct the weight and reps, or discard the set.
- Bar speed per rep, worked out on the Pi from the accelerometer (gravity removed, integrated to velocity, split into the reps you entered), shown as a bar speed per rep graph and a velocity trace. Unvalidated: it's only been tested on simulated lifts, not a real barbell. The estimated-RPE graph is still hidden until the model exists.

**Constraints:**
- Mobile web only, on a phone-width screen.
- Plain `http://` from the Pi, so no camera access, Web Share or other secure-context browser features.
- A Pi Zero's limited CPU and memory.
- The app is built one feature at a time, at the user's pace.

**Terminology:**
- **Set:** one recording.
- **Reps:** the reps entered before the set.
- **Bar speed:** mean concentric velocity, in m/s.
- **Estimated RPE:** the model's prediction, never "your RPE".

**Undecided:**
- **Decided 2026-12-12:** after each set, the lifter rates their own RPE on the saved screen, shown alongside the estimated RPE (their choice over rating first). The exact control is not designed yet.
- The model itself.
- What Past lifts shows.
- Whether weights can also be entered in pounds.

## Brand Commitments

- **Name:** RPECalc. Never "LiftSense".
- **Voice:** plain, direct, sentence case. Name things the way a lifter would ("Bar speed", "Past lifts"). Errors say what went wrong and how to fix it.
- **Visual identity:** the night theme, palette and IBM Plex Sans were chosen by the user and are binding. Record them in DESIGN.md rather than changing them.

## Evidence on Hand

- **No real sensor recordings exist yet.** The MPU6050 stopped responding on 2026-12-12 and needs reconnecting.
- **No trained model exists**, so the dashboard shows no RPE estimates. Bar speed is calculated, but only checked against simulated sets with known speeds (within about 10%), never a real bar. The preliminary build has no demo mode or made-up data.
- Do not present example numbers, accuracy figures or results as real until they are measured.

## Product Principles

1. **Estimates are labelled as estimates.** Never present made-up or modelled numbers as measurements.
2. **Personal over universal.** Every prediction comes from this lifter's own data, not population averages.
3. **Between sets, seconds matter.** Anything done mid-session must be quick, large-target and glanceable.
4. **Works in the gym with nothing else.** Offline, self-contained, and robust to a phone going to the camera and back.
5. **Data integrity first.** Never lose or corrupt a recorded set, which means safe shutdown, clear errors and no silent failures.
