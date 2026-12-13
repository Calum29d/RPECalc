# RPECalc

A barbell-mounted sensor that predicts **Rate of Perceived Exertion (RPE)** for the squat, bench press and deadlift, using a machine learning model trained on one lifter's own data.

> **Status:** early development. The hardware isn't connected yet, and no accuracy results have been measured.

## Research question

Can a personalised machine learning model accurately predict a powerlifter's reported RPE from barbell-mounted inertial sensor data?

RPE is subjective: two lifters moving the bar at the same speed can report different RPEs. So RPECalc learns *one* lifter's relationship between bar movement and reported effort, rather than using a universal velocity-to-RPE formula. Predictions are estimates, not measurements.

## How it works (planned)

```text
MPU6050 (accelerometer + gyroscope)
  → I2C → Python data acquisition on a Raspberry Pi Zero 2 W
  → filtering and gravity compensation
  → velocity estimation and rep detection
  → feature extraction (e.g. mean concentric velocity, velocity loss)
  → personalised ML model → predicted RPE
  → Flask API + SQLite → mobile web dashboard over local Wi-Fi
```

Models are trained on a PC and copied to the Pi for lightweight inference. The system is designed to work in the gym without an internet connection.

## Hardware

- Raspberry Pi Zero 2 W (quad-core ARM, 512MB RAM)
- MPU6050 6-axis IMU
- 32GB microSD card, Raspberry Pi OS Lite (64-bit)

## Tech stack

Python, NumPy, SciPy, smbus2, scikit-learn, Flask, SQLite, HTML/CSS/JavaScript, pytest.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Shutting down from the dashboard

The Shut down button on the dashboard needs a one-time setup on the Pi, because
powering off needs permission. In the project folder on the Pi, run:

    sudo sh deploy/allow-shutdown.sh

It lets your user run `shutdown -h now` without a password, and nothing else.
If a set is being recorded when you shut down, it's saved first. Switch the
battery off only once the dashboard says "Safe to switch off" and the Pi's
green light is off.

## Roadmap

1. Environment setup
2. Software preparation with simulated sensor data
3. Hardware integration
4. Signal processing
5. Data collection
6. Machine learning
7. Web application
8. Portable device
9. Documentation and evaluation
