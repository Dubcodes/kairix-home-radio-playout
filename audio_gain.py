"""Conservative track attenuation for LibVLC's per-player software volume.

LibVLC volume 100 is nominal 0 dB. This backend does not provide a verified
calibrated positive-gain stage, so requested boosts remain unapplied.
"""
import math


def track_gain_db(analysis, *, target=-16, peak_ceiling=-1, max_boost=6,
                  max_cut=18):
    """Return a nonpositive dB adjustment, or zero for unusable analysis."""
    if not isinstance(analysis, dict):
        return 0.0
    loudness = analysis.get('lufs')
    peak = analysis.get('true_peak_dbtp')
    if (type(loudness) not in (int, float) or type(peak) not in (int, float)
            or not math.isfinite(loudness) or not math.isfinite(peak)
            or not -100 < loudness < 10 or not -100 < peak < 20):
        return 0.0
    # max_boost is retained as a policy setting for a future calibrated stage.
    wanted = max(-max_cut, min(max_boost, target - loudness))
    return min(0.0, wanted, peak_ceiling - peak)


def effective_volume(master, category, gain_db=0, envelope=1):
    """One authoritative VLC volume calculation; never exceed nominal 100."""
    return max(0, min(100, round(master * category / 100
                                 * 10 ** (min(0, gain_db) / 20)
                                 * max(0, min(1, envelope)))))
