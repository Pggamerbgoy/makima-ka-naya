"""
tests/live/test_voice_hardware_live.py — Live audio hardware device & PCM playback test
extracted from verify_gemini_live.py. Run via `python -m pytest tests/live -q`.
"""

from makima.voice.audio_io import AudioIO


def test_audio_hardware_and_pcm_streaming():
    devices = AudioIO.list_audio_devices()
    assert isinstance(devices, list)
    assert len(devices) > 0

    AudioIO.stop_playback()

    dummy_pcm = b"\x00\x00" * 1024
    res = AudioIO.play_pcm_chunk(dummy_pcm)
    assert res is True
    AudioIO.stop_playback()
