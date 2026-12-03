from scripts.mastering import load_audio
from scripts.presets import platform_presets
from scripts.utils import analyze_loudness


def recommend_gain(file_path, platform_name):
    audio = load_audio(file_path)
    current_lufs = analyze_loudness(audio.data, audio.rate)
    preset = platform_presets.get(platform_name, platform_presets["Spotify"])
    target_lufs = preset["target_lufs"]
    return {
        "current_lufs": current_lufs,
        "target_lufs": target_lufs,
        "recommended_gain": target_lufs - current_lufs,
    }
