"""
Mastering chain. All processing is done in float64 with shape (frames, 2) and
full scale = 1.0. Conversion to integer PCM happens only when a file is written.
"""
from dataclasses import dataclass

import numpy as np
import soundfile as sf
from pydub import AudioSegment
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, resample_poly, sosfilt

from scripts.custom_processing_dialog import load_settings_from_file
from scripts.presets import platform_presets
from scripts.utils import analyze_loudness

CEILING_DB = -1.0       # true peak ceiling (dBTP)
OVERSAMPLE = 4          # oversampling factor for true peak detection


@dataclass
class Audio:
    data: np.ndarray    # float64, shape (frames, 2)
    rate: int
    bit_depth: int      # bit depth used when the audio is written


def load_audio(path):
    info = sf.info(path)
    if info.channels != 2:
        raise ValueError("Input file must be stereo (2 channels).")
    data, rate = sf.read(path, dtype="float64", always_2d=True)
    if len(data) < int(0.4 * rate) + 1:
        raise ValueError("Audio is too short (at least 0.4 seconds is needed).")
    if not np.isfinite(data).all():
        raise ValueError("Audio contains invalid samples.")
    if not np.any(data):
        raise ValueError("Audio is completely silent.")
    bits = {"PCM_U8": 8, "PCM_S8": 8, "PCM_16": 16, "PCM_24": 24}.get(info.subtype, 32)
    return Audio(data, rate, bits)


def db_to_gain(db):
    return 10.0 ** (db / 20.0)


# --- EQ: low shelf + high shelf ---
def _shelf_filter(samples, sr, cutoff, gain_db, shelf_type):
    fc = min(cutoff / (0.5 * sr), 0.99)
    sos = butter(2, fc, btype=shelf_type, output="sos")
    band = sosfilt(sos, samples, axis=0)
    return samples + band * (db_to_gain(gain_db) - 1)


def apply_eq(data, sr, amount=0):
    if amount == 0:
        return data
    gain_db = amount * 0.5  # slider ±10 -> ±5 dB
    data = _shelf_filter(data, sr, 200, gain_db, "low")
    return _shelf_filter(data, sr, 8000, gain_db, "high")


# --- Stereo Width: M/S matrix ---
def apply_stereo_width(data, amount=0):
    if amount == 0:
        return data
    mid = (data[:, 0] + data[:, 1]) * 0.5
    side = (data[:, 0] - data[:, 1]) * 0.5 * db_to_gain(amount)
    return np.stack([mid + side, mid - side], axis=1)


# --- Saturation: normalized tanh ---
def apply_saturation(data, amount=0):
    if amount <= 0:
        return data
    drive = 1.0 + amount / 10.0 * 4.0   # 1..10 -> drive 1.4..5.0
    return np.tanh(data * drive) / np.tanh(drive)


# --- Compressor: linked stereo, threshold -20 dBFS, 4:1 ---
def apply_compressor(data, sr, threshold_db=-20.0, ratio=4.0,
                     attack_ms=5.0, release_ms=50.0):
    block = max(1, int(sr / 1000))      # 1 ms control blocks
    n = len(data)
    starts = np.arange(0, n, block)
    sizes = np.diff(np.append(starts, n))
    power = np.add.reduceat(np.mean(data ** 2, axis=1), starts) / sizes
    window = max(1, int(round(attack_ms)))
    power = uniform_filter1d(power, size=window, origin=(window - 1) // 2, mode="nearest")
    level_db = 10 * np.log10(power + 1e-20)
    target = np.maximum(level_db - threshold_db, 0.0) * (1 - 1 / ratio)

    att = np.exp(-1.0 / attack_ms)
    rel = np.exp(-1.0 / release_ms)
    reduction = np.empty_like(target)
    current = 0.0
    for i, wanted in enumerate(target):
        coef = att if wanted > current else rel
        current = coef * current + (1 - coef) * wanted
        reduction[i] = current

    centers = starts + (sizes - 1) / 2.0
    gain = db_to_gain(-np.interp(np.arange(n), centers, reduction))
    return data * gain[:, None]


# --- True peak ---
def _peak_per_sample(data):
    """Largest absolute value around each sample, including inter-sample peaks."""
    peaks = np.max(np.abs(data), axis=1)
    for ch in range(data.shape[1]):
        up = np.abs(resample_poly(data[:, ch], OVERSAMPLE, 1))
        up = up[: len(data) * OVERSAMPLE].reshape(len(data), OVERSAMPLE).max(axis=1)
        # a peak between two samples must also lower the gain of the next one
        peaks = np.maximum(peaks, up)
        peaks[1:] = np.maximum(peaks[1:], up[:-1])
    return peaks


def true_peak_db(data):
    return 20 * np.log10(np.max(_peak_per_sample(data)) + 1e-12)


# --- True Peak Limiter ---
def apply_limiter(data, sr, threshold_db=CEILING_DB):
    threshold = db_to_gain(threshold_db - 0.05)     # small safety margin
    needed = np.minimum(1.0, threshold / (_peak_per_sample(data) + 1e-12))
    half = max(1, int(0.01 * sr))
    # The minimum filter covers the whole averaging window, so the smoothed
    # gain can never be higher than the gain a peak needs.
    held = minimum_filter1d(needed, size=4 * half + 1, mode="nearest")
    gain = uniform_filter1d(held, size=2 * half + 1, mode="nearest")
    out = data * gain[:, None]
    # Gain modulation can shift inter-sample peaks very slightly: trim the rest.
    excess = true_peak_db(out) - threshold_db
    if excess > 0:
        out *= db_to_gain(-excess - 0.01)
    return out


def resample(data, source_rate, target_rate):
    if source_rate == target_rate:
        return data
    g = np.gcd(source_rate, target_rate)
    return resample_poly(data, target_rate // g, source_rate // g, axis=0)


# --- Dither (TPDF) + quantization ---
def quantize(data, bit_depth, seed=None):
    """Round to the PCM grid of `bit_depth` with TPDF dither, still as float."""
    rng = np.random.default_rng(seed)
    scale = 2.0 ** (bit_depth - 1)
    noise = rng.random(data.shape) - rng.random(data.shape)     # ±1 LSB
    ints = np.clip(np.round(data * scale + noise), -scale, scale - 1)
    return ints / scale


def to_segment(audio):
    """pydub segment (32-bit) for encoders that need ffmpeg, such as MP3."""
    scale = 2.0 ** 31
    ints = np.clip(np.round(audio.data * scale), -scale, scale - 1).astype(np.int32)
    return AudioSegment(ints.tobytes(), frame_rate=audio.rate, sample_width=4, channels=2)


def export_audio(audio, path, fmt):
    if fmt in ("wav", "flac"):
        subtype = "PCM_24" if audio.bit_depth >= 24 else "PCM_16"
        sf.write(path, audio.data, audio.rate, subtype=subtype, format=fmt.upper())
    else:
        to_segment(audio).export(path, format=fmt, bitrate="320k").close()


# --- Main Mastering Function ---
def master_audio(file_path, gain_db, use_eq, use_width, use_saturation, platform,
                 progress_callback, use_compressor=False):
    if not np.isfinite(gain_db):
        raise ValueError("Gain must be a finite number.")
    original = load_audio(file_path)
    sr = original.rate
    progress_callback(10)

    data = original.data / np.max(np.abs(original.data))    # peak normalize
    progress_callback(20)

    settings = load_settings_from_file()
    if use_eq:
        data = apply_eq(data, sr, settings["eq"])
    progress_callback(35)
    if use_width:
        data = apply_stereo_width(data, settings["width"])
    progress_callback(50)
    if use_saturation:
        data = apply_saturation(data, settings["saturation"])
    progress_callback(65)

    # Gain is the drive into the compressor. Without the compressor it has no
    # effect, because loudness normalization sets the final level.
    if use_compressor:
        data = apply_compressor(data * db_to_gain(gain_db), sr)
    progress_callback(75)

    preset = platform_presets[platform]
    rate = preset["sample_rate"]
    data = resample(data, sr, rate)
    target = preset["target_lufs"]

    # Limiting lowers loudness, so correct the drive a few times.
    drive_db = target - analyze_loudness(data, rate)
    if not np.isfinite(drive_db):
        raise ValueError("Audio is too quiet to measure its loudness.")
    for _ in range(4):
        limited = apply_limiter(data * db_to_gain(drive_db), rate)
        error = target - analyze_loudness(limited, rate)
        if abs(error) <= 0.1:
            break
        drive_db += error
    progress_callback(94)

    final = Audio(quantize(limited, preset["bit_depth"]), rate, preset["bit_depth"])
    progress_callback(100)
    return original, final, preset
