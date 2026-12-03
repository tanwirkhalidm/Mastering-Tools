import numpy as np
import pyloudnorm as pyln


def _as_stereo_float(data):
    data = np.asarray(data)
    if not np.issubdtype(data.dtype, np.floating):
        raise TypeError("Audio data must be float with full scale = 1.0")
    if data.ndim == 1:
        data = np.stack([data, data], axis=1)
    return data


def analyze_loudness(data, sample_rate):
    """Integrated loudness (LUFS) of float audio with full scale = 1.0."""
    return pyln.Meter(sample_rate).integrated_loudness(_as_stereo_float(data))


def analyze_peak_rms(data):
    """Sample peak and RMS in dBFS of float audio with full scale = 1.0."""
    data = _as_stereo_float(data)
    peak = np.max(np.abs(data))
    rms = np.sqrt(np.mean(data ** 2))
    return 20 * np.log10(peak + 1e-12), 20 * np.log10(rms + 1e-12)


def get_loudness_hint_for_lang(measured_lufs, target_lufs, lang="en"):
    diff = measured_lufs - target_lufs
    abs_diff = abs(diff)

    hints = {
        "en": {
            "perfect": "Perfect! Your audio matches the platform loudness target.",
            "too_loud": f"Your audio is too loud by {abs_diff:.2f} dB. Try reducing gain.",
            "too_soft": f"Your audio is too soft by {abs_diff:.2f} dB. Try increasing gain."
        },
        "id": {
            "perfect": "Sempurna! Audio Anda sudah sesuai target platform.",
            "too_loud": f"Audio Anda terlalu keras sebesar {abs_diff:.2f} dB. Coba kurangi gain.",
            "too_soft": f"Audio Anda terlalu pelan sebesar {abs_diff:.2f} dB. Coba tambahkan gain."
        }
    }

    if abs_diff < 1.0:
        return hints[lang]["perfect"]
    elif diff > 0:
        return hints[lang]["too_loud"]
    else:
        return hints[lang]["too_soft"]


def format_time(seconds):
    """Format detik ke dalam format mm:ss."""
    m, s = divmod(int(seconds), 60)
    return f"{m:02}:{s:02}"
