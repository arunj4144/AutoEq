import numpy as np
import sounddevice as sd
from scipy.signal import welch
import csv
import time
import os

# ============================================================
# Configuration
# ============================================================
DURATION = 10           # Duration of pink noise playback (seconds)
SAMPLE_RATE = 44100     # Audio sample rate (Hz)
MAX_BOOST = 10.0        # Hard ceiling for any boost (dB)
MAX_CUT = -15.0         # Hard floor for any cut (dB)

# Dead-zone: deviations smaller than this are left at 0 dB.
# This prevents the EQ from chasing tiny, inaudible room variations.
DEAD_ZONE_DB = 3.0

# Correction strength (0.0 = no correction, 1.0 = full correction).
# 0.6 means we only correct 60% of the measured deviation — this gives
# a natural, musical result rather than a clinically flat response.
CORRECTION_STRENGTH = 0.6

# Smoothing passes: number of times to apply a 3-band moving average
# to the correction curve. More passes = smoother, gentler curve.
SMOOTHING_PASSES = 2

# Standard 31-band Equalizer frequencies (ISO preferred)
FREQ_BANDS = [
    20, 25, 31, 40, 50, 63, 80, 100, 125, 160, 200, 250,
    315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500,
    3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000, 20000
]


def generate_pink_noise(num_samples):
    """
    Generate pink noise using the FFT method.
    Pink noise has equal energy per octave — ideal for room measurement.
    """
    white = np.random.randn(num_samples)
    X = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(num_samples)
    freqs[0] = 1  # Avoid division by zero at DC
    X = X / np.sqrt(freqs)
    pink = np.fft.irfft(X)
    return pink


def smooth_curve(values, passes=1):
    """
    Apply a simple 3-point moving average to smooth the EQ curve.
    Edges are handled by keeping the original values.
    """
    result = np.array(values, dtype=float)
    for _ in range(passes):
        smoothed = np.copy(result)
        for i in range(1, len(result) - 1):
            smoothed[i] = (result[i - 1] + result[i] + result[i + 1]) / 3.0
        result = smoothed
    return result


def apply_dead_zone(gain, threshold):
    """
    If the absolute gain is below the dead-zone threshold, zero it out.
    Otherwise, reduce the gain by the threshold amount (soft knee).
    This avoids correcting inaudible micro-deviations.
    """
    if abs(gain) <= threshold:
        return 0.0
    elif gain > 0:
        return gain - threshold
    else:
        return gain + threshold


def main():
    print("=" * 50)
    print("  Room EQ Analyzer v2 — Musical Correction Mode")
    print("=" * 50)
    print()
    print("This algorithm focuses on correcting only significant")
    print("peaks and dips while keeping the mid-range near 0 dB.")
    print()
    print("Settings:")
    print(f"  Max boost:  +{MAX_BOOST} dB")
    print(f"  Max cut:    {MAX_CUT} dB")
    print(f"  Dead zone:  ±{DEAD_ZONE_DB} dB (smaller deviations ignored)")
    print(f"  Correction: {int(CORRECTION_STRENGTH * 100)}% of measured deviation")
    print(f"  Smoothing:  {SMOOTHING_PASSES} passes")
    print()
    print("Please ensure your microphone and speakers are active.")
    print("The PC will play pink noise for 10 seconds.")
    print("Stay as quiet as possible during playback.")
    print()

    for i in range(5, 0, -1):
        print(f"  Starting in {i}...", end='\r')
        time.sleep(1)
    print("  Starting now!      ")
    print()

    # ----------------------------------------------------------
    # 1. Generate Pink Noise
    # ----------------------------------------------------------
    print("[1/5] Generating pink noise...")
    num_samples = DURATION * SAMPLE_RATE
    noise = generate_pink_noise(num_samples)

    # Normalize to ~-6 dBFS to avoid clipping
    noise = noise / np.max(np.abs(noise)) * 0.5

    # ----------------------------------------------------------
    # 2. Play and Record Simultaneously
    # ----------------------------------------------------------
    print(f"[2/5] Playing and recording ({DURATION}s)... stay quiet!")
    try:
        recording = sd.playrec(noise, samplerate=SAMPLE_RATE, channels=1, dtype='float32')
        sd.wait()
    except Exception as e:
        print(f"\n  ERROR: {e}")
        print("  Please check your default audio input/output devices.")
        return

    recording = recording.flatten()
    print("  Recording complete.")

    # ----------------------------------------------------------
    # 3. Frequency Analysis (Welch PSD)
    # ----------------------------------------------------------
    print("[3/5] Analyzing frequency response...")

    # Trim first 1s and last 0.5s to remove transients
    start_idx = SAMPLE_RATE
    end_idx = len(recording) - int(SAMPLE_RATE * 0.5)

    if start_idx >= end_idx:
        print("  ERROR: Recording too short for analysis.")
        return

    valid_audio = recording[start_idx:end_idx]

    # Welch PSD with large window for good low-frequency resolution
    f, Pxx = welch(valid_audio, fs=SAMPLE_RATE, nperseg=16384)

    # ----------------------------------------------------------
    # 4. Measure Power in 1/3 Octave Bands
    # ----------------------------------------------------------
    band_powers = []
    for fc in FREQ_BANDS:
        f_lower = fc / (2 ** (1 / 6))
        f_upper = fc * (2 ** (1 / 6))

        idx = np.where((f >= f_lower) & (f <= f_upper))[0]
        if len(idx) > 0:
            power = np.sum(Pxx[idx])
        else:
            power = 1e-12  # Prevent log(0)

        band_powers.append(power)

    band_dbs = 10 * np.log10(band_powers)

    # ----------------------------------------------------------
    # 5. Calculate EQ Correction (Musical Algorithm)
    # ----------------------------------------------------------
    print("[4/5] Computing musical EQ correction...")

    # Reference: average of the broad mid-range (315 Hz – 3150 Hz).
    # This is the region our ears are most sensitive to, and it's
    # also the region where most room acoustics are reasonably flat.
    ref_idx_start = FREQ_BANDS.index(315)
    ref_idx_end = FREQ_BANDS.index(3150)
    ref_db = np.mean(band_dbs[ref_idx_start:ref_idx_end + 1])

    # Step A: Compute raw deviation from reference
    raw_deviations = ref_db - band_dbs

    # Step B: Apply partial correction (don't fully flatten — keep it musical)
    partial_gains = raw_deviations * CORRECTION_STRENGTH

    # Step C: Apply dead-zone (ignore small deviations)
    dead_zoned_gains = np.array([apply_dead_zone(g, DEAD_ZONE_DB) for g in partial_gains])

    # Step D: Smooth the curve to avoid harsh frequency jumps
    smoothed_gains = smooth_curve(dead_zoned_gains, passes=SMOOTHING_PASSES)

    # Step E: Apply hard limits and subsonic protection
    gains = []
    notes = []
    for i, g in enumerate(smoothed_gains):
        freq = FREQ_BANDS[i]
        raw = raw_deviations[i]
        final = g

        # Subsonic protection: cap boost at +5 dB for ≤40 Hz
        if freq <= 40 and final > 5.0:
            final = 5.0

        # Hard limits
        final = max(MAX_CUT, min(MAX_BOOST, final))
        final = round(final, 1)

        # Generate descriptive note
        if abs(final) == 0.0:
            note = "Flat — no correction needed"
        elif final > 0 and raw > MAX_BOOST / CORRECTION_STRENGTH:
            note = f"Boost capped (raw deviation: +{raw:.1f}dB)"
        elif final < 0 and raw < MAX_CUT / CORRECTION_STRENGTH:
            note = f"Cut capped (raw deviation: {raw:.1f}dB)"
        elif freq <= 40 and final == 5.0:
            note = "Subsonic boost capped for speaker safety"
        elif final > 3.0:
            note = "Significant valley — boosted"
        elif final < -3.0:
            note = "Significant peak — cut"
        elif abs(final) > 0:
            note = "Minor correction"
        else:
            note = ""

        gains.append(final)
        notes.append(note)

    # ----------------------------------------------------------
    # 6. Save to CSV
    # ----------------------------------------------------------
    print("[5/5] Writing CSV output...")
    script_dir = os.path.dirname(os.path.abspath(__file__))
    csv_path = os.path.join(script_dir, "generated_eq_correction.csv")

    with open(csv_path, 'w', newline='', encoding='utf-8') as file:
        writer = csv.writer(file)
        writer.writerow(["Frequency (Hz)", "Gain (dB)", "Notes"])

        for fc, g, n in zip(FREQ_BANDS, gains, notes):
            writer.writerow([fc, g, n])

        writer.writerow([])
        writer.writerow(["GraphicEQ Line (paste directly into Equalizer APO config.txt):"])

        eq_parts = [f"{fc} {g:.1f}" for fc, g in zip(FREQ_BANDS, gains)]
        eq_str = "GraphicEQ: " + "; ".join(eq_parts)
        writer.writerow([eq_str])

    # Print summary
    print()
    print("=" * 50)
    print("  DONE — EQ correction generated successfully!")
    print("=" * 50)
    print(f"  Output: {csv_path}")
    print()
    print("  Correction summary:")
    for fc, g in zip(FREQ_BANDS, gains):
        bar_len = int(abs(g) * 2)
        if g > 0:
            bar = " " * 20 + "#" * bar_len
            label = f"+{g:.1f} dB"
        elif g < 0:
            bar = " " * max(0, 20 - bar_len) + "#" * bar_len
            label = f"{g:.1f} dB"
        else:
            bar = " " * 20 + "-"
            label = " 0.0 dB"
        print(f"  {fc:>6} Hz |{bar} {label}")
    print()


if __name__ == "__main__":
    main()
