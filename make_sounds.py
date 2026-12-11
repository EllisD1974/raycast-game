"""Make the game's sound effects: renders each sound's sfxr settings in assets/sounds/<name>.json to <name>.wav.

    python make_sounds.py            # writes the stock sounds' settings if they are missing, renders what changed
    python make_sounds.py --force    # renders every sound again

The settings are those of sfxr, in the form jsfxr (https://sfxr.me) copies them: design a sound there, copy it as
JSON and paste it over a sound's .json file, then run this again. A sound's .wav is only made again when its .json is
newer, so a .wav made with another tool (one with no .json, or one newer than its .json) is left alone.

A sound in VARIANTS is rendered several times, as <name>.wav, <name>-2.wav..., each a little higher or lower and with
its own noise, and the game picks one at random each time it plays it (footsteps that do not all sound the same).

The synthesizer is a port of jsfxr's (released into the public domain under the Unlicense), itself a port of
DrPetter's sfxr (MIT license). It only makes the files: the game plays the .wav files and does not import this.
"""
import json
import math
import os
import random
import struct
import sys
import wave
import zlib

from sound import SOUND_NAMES

SOUNDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "sounds")
RATE = 44100
OVERSAMPLING = 8
SQUARE, SAWTOOTH, SINE, NOISE = 0, 1, 2, 3

# jsfxr's defaults: a setting left out of a sound's file is this.
DEFAULTS = {
    "wave_type": SQUARE,
    "p_env_attack": 0.0, "p_env_sustain": 0.3, "p_env_punch": 0.0, "p_env_decay": 0.4,
    "p_base_freq": 0.3, "p_freq_limit": 0.0, "p_freq_ramp": 0.0, "p_freq_dramp": 0.0,
    "p_vib_strength": 0.0, "p_vib_speed": 0.0,
    "p_arp_mod": 0.0, "p_arp_speed": 0.0,
    "p_duty": 0.0, "p_duty_ramp": 0.0,
    "p_repeat_speed": 0.0,
    "p_pha_offset": 0.0, "p_pha_ramp": 0.0,
    "p_lpf_freq": 1.0, "p_lpf_ramp": 0.0, "p_lpf_resonance": 0.0,
    "p_hpf_freq": 0.0, "p_hpf_ramp": 0.0,
    "sound_vol": 0.5,
}

# The stock sounds (see sound.SOUND_NAMES for when the game plays each). Starting points to change in jsfxr.
STOCK = {
    "shot": {"wave_type": NOISE, "p_base_freq": 0.42, "p_freq_ramp": -0.25, "p_env_sustain": 0.06,
             "p_env_punch": 0.55, "p_env_decay": 0.28, "p_hpf_freq": 0.05, "p_pha_offset": 0.1, "sound_vol": 0.27},
    "swing": {"wave_type": NOISE, "p_base_freq": 0.55, "p_freq_ramp": -0.15, "p_env_attack": 0.1,
              "p_env_sustain": 0.05, "p_env_decay": 0.16, "p_lpf_freq": 0.35, "p_lpf_ramp": 0.3, "p_hpf_freq": 0.1,
              "sound_vol": 0.35},
    "impact": {"wave_type": NOISE, "p_base_freq": 0.6, "p_freq_ramp": -0.4, "p_env_sustain": 0.02,
               "p_env_punch": 0.3, "p_env_decay": 0.18, "p_hpf_freq": 0.15, "sound_vol": 0.3},
    "hit": {"wave_type": NOISE, "p_base_freq": 0.3, "p_freq_ramp": -0.5, "p_env_sustain": 0.03, "p_env_decay": 0.2,
            "p_lpf_freq": 0.6, "sound_vol": 0.3},
    "explosion": {"wave_type": NOISE, "p_base_freq": 0.12, "p_freq_ramp": -0.04, "p_env_sustain": 0.3,
                  "p_env_punch": 0.7, "p_env_decay": 0.55, "p_pha_offset": 0.25, "p_pha_ramp": -0.1,
                  "sound_vol": 0.17},
    "reload": {"wave_type": SQUARE, "p_base_freq": 0.45, "p_freq_ramp": -0.3, "p_arp_mod": 0.5, "p_arp_speed": 0.6,
               "p_duty": 0.6, "p_env_sustain": 0.05, "p_env_decay": 0.15, "p_lpf_freq": 0.5, "p_hpf_freq": 0.2,
               "sound_vol": 0.35},
    "pickup": {"wave_type": SQUARE, "p_base_freq": 0.45, "p_env_sustain": 0.05, "p_env_punch": 0.45,
               "p_env_decay": 0.25, "p_arp_speed": 0.62, "p_arp_mod": 0.4, "sound_vol": 0.3},
    "buy": {"wave_type": SQUARE, "p_base_freq": 0.5, "p_env_sustain": 0.06, "p_env_punch": 0.5, "p_env_decay": 0.3,
            "p_arp_speed": 0.55, "p_arp_mod": 0.55, "sound_vol": 0.3},
    "step": {"wave_type": NOISE, "p_base_freq": 0.25, "p_freq_ramp": -0.3, "p_env_sustain": 0.03,
             "p_env_decay": 0.2, "p_lpf_freq": 0.3, "sound_vol": 0.3},
    "land": {"wave_type": NOISE, "p_base_freq": 0.12, "p_freq_ramp": -0.2, "p_env_sustain": 0.02, "p_env_punch": 0.4,
             "p_env_decay": 0.28, "p_lpf_freq": 0.25, "sound_vol": 0.3},
    "hurt": {"wave_type": SAWTOOTH, "p_base_freq": 0.25, "p_freq_ramp": -0.35, "p_env_sustain": 0.08,
             "p_env_decay": 0.2, "p_lpf_freq": 0.5, "sound_vol": 0.3},
}

VARIANTS = {"step": 4, "land": 2}           # sound -> how many variants of it to render
VARIANT_PITCH = 0.06                        # each variant's base frequency is up to this share higher or lower


def settings_of(data):
    """A sound's settings: DEFAULTS with what `data` (a jsfxr JSON object) sets; anything else in it is ignored."""
    out = dict(DEFAULTS)
    for key in DEFAULTS:
        if isinstance(data.get(key), (int, float)) and not isinstance(data.get(key), bool):
            out[key] = data[key]
    out["wave_type"] = int(out["wave_type"]) if int(out["wave_type"]) in (SQUARE, SAWTOOTH, SINE, NOISE) else SQUARE
    return out


def synthesize(ps, rng=None):
    """The sound sfxr makes of settings `ps` (see settings_of): a list of samples from -1 to 1 at RATE a second.
    `rng` draws the noise (a seeded one gives the same sound each time)."""
    rng = rng or random.Random()

    # (jsfxr's initForRepeat: what a repeat sets back)
    def start():
        period = 100 / (ps["p_base_freq"] ** 2 + 0.001)
        arp_mod = ps["p_arp_mod"]
        arp_mult = 1 - arp_mod ** 2 * 0.9 if arp_mod >= 0 else 1 + arp_mod ** 2 * 10
        arp_time = 0 if ps["p_arp_speed"] == 1 else math.floor((1 - ps["p_arp_speed"]) ** 2 * 20000 + 32)
        return dict(period=period, period_mult=1 - ps["p_freq_ramp"] ** 3 * 0.01,
                    period_mult_slide=-ps["p_freq_dramp"] ** 3 * 0.000001,
                    duty=0.5 - ps["p_duty"] * 0.5, duty_slide=-ps["p_duty_ramp"] * 0.00005,
                    arp_mult=arp_mult, arp_time=arp_time)

    s = start()
    period_max = 100 / (ps["p_freq_limit"] ** 2 + 0.001)
    cutoff = ps["p_freq_limit"] > 0
    shape = ps["wave_type"]
    fltw = ps["p_lpf_freq"] ** 3 * 0.1
    low_pass = ps["p_lpf_freq"] != 1
    fltw_d = 1 + ps["p_lpf_ramp"] * 0.0001
    fltdmp = min(0.8, 5 / (1 + ps["p_lpf_resonance"] ** 2 * 20) * (0.01 + fltw))
    flthp = ps["p_hpf_freq"] ** 2 * 0.1
    flthp_d = 1 + ps["p_hpf_ramp"] * 0.0003
    vib_speed = ps["p_vib_speed"] ** 2 * 0.01
    vib_amp = ps["p_vib_strength"] * 0.5
    env_length = [math.floor(ps["p_env_attack"] ** 2 * 100000), math.floor(ps["p_env_sustain"] ** 2 * 100000),
                  math.floor(ps["p_env_decay"] ** 2 * 100000)]
    punch = ps["p_env_punch"]
    flanger = math.copysign(ps["p_pha_offset"] ** 2 * 1020, ps["p_pha_offset"])
    flanger_slide = math.copysign(ps["p_pha_ramp"] ** 2, ps["p_pha_ramp"])
    repeat_time = 0 if ps["p_repeat_speed"] == 0 else math.floor((1 - ps["p_repeat_speed"]) ** 2 * 20000 + 32)
    gain = math.exp(ps["sound_vol"]) - 1

    fltp = fltdp = fltphp = 0.0
    noise = [rng.uniform(-1, 1) for _ in range(32)]
    stage = elapsed = since_repeat = 0
    vib_phase = 0.0
    phase = ipp = 0
    flanger_buffer = [0.0] * 1024
    out = []
    t = 0
    while True:
        since_repeat += 1
        if repeat_time and since_repeat >= repeat_time:
            since_repeat = 0
            s = start()
        if s["arp_time"] and t >= s["arp_time"]:
            s["arp_time"] = 0
            s["period"] *= s["arp_mult"]
        t += 1
        s["period_mult"] += s["period_mult_slide"]
        s["period"] *= s["period_mult"]
        if s["period"] > period_max:
            s["period"] = period_max
            if cutoff:
                break
        rfperiod = s["period"]
        if vib_amp > 0:
            vib_phase += vib_speed
            rfperiod = s["period"] * (1 + math.sin(vib_phase) * vib_amp)
        iperiod = max(OVERSAMPLING, math.floor(rfperiod))
        s["duty"] = min(0.5, max(0.0, s["duty"] + s["duty_slide"]))
        elapsed += 1
        if elapsed > env_length[stage]:
            elapsed = 0
            stage += 1
            if stage > 2:
                break
        envf = elapsed / env_length[stage] if env_length[stage] else 1.0
        if stage == 0:
            env_vol = envf
        elif stage == 1:
            env_vol = 1 + (1 - envf) * 2 * punch
        else:
            env_vol = 1 - envf
        flanger += flanger_slide
        iphase = min(1023, abs(math.floor(flanger)))
        if flthp_d != 0:
            flthp = min(0.1, max(0.00001, flthp * flthp_d))
        sample = 0.0
        duty = s["duty"]
        for _ in range(OVERSAMPLING):
            phase += 1
            if phase >= iperiod:
                phase %= iperiod
                if shape == NOISE:
                    noise = [rng.uniform(-1, 1) for _ in range(32)]
            fp = phase / iperiod
            if shape == SQUARE:
                sub = 0.5 if fp < duty else -0.5
            elif shape == SAWTOOTH:
                sub = 1 - fp * 2
            elif shape == SINE:
                sub = math.sin(fp * 2 * math.pi)
            else:
                sub = noise[phase * 32 // iperiod]
            pp = fltp                                   # low-pass filter
            fltw = min(0.1, max(0.0, fltw * fltw_d))
            if low_pass:
                fltdp += (sub - fltp) * fltw
                fltdp -= fltdp * fltdmp
            else:
                fltp, fltdp = sub, 0.0
            fltp += fltdp
            fltphp += fltp - pp                         # high-pass filter
            fltphp -= fltphp * flthp
            sub = fltphp
            flanger_buffer[ipp & 1023] = sub            # flanger
            sub += flanger_buffer[(ipp - iphase + 1024) & 1023]
            ipp = (ipp + 1) & 1023
            sample += sub * env_vol
        out.append(max(-1.0, min(1.0, sample / OVERSAMPLING * gain)))
    return out


def write_wav(path, samples):
    """Save samples (-1 to 1) as a 16 bit mono WAV file at RATE."""
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(b"".join(struct.pack("<h", max(-32768, min(32767, round(v * 32767)))) for v in samples))


def render(json_path, wav_path):
    """Render one sound's settings file to its WAV (and its variants beside it, for a sound in VARIANTS). The noise
    is seeded by the sound's name, so it comes out the same each time."""
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{json_path} is not a JSON object of sfxr settings")
    name = os.path.splitext(os.path.basename(json_path))[0]
    settings = settings_of(data)
    for n in range(1, VARIANTS.get(name, 1) + 1):
        rng = random.Random(zlib.crc32(f"{name}-{n}".encode()) if n > 1 else zlib.crc32(name.encode()))
        varied = dict(settings)
        if n > 1:
            varied["p_base_freq"] = settings["p_base_freq"] * (1 + rng.uniform(-VARIANT_PITCH, VARIANT_PITCH))
        write_wav(wav_path if n == 1 else f"{wav_path[:-4]}-{n}.wav", synthesize(varied, rng))


def main(folder=SOUNDS_PATH, force=False):
    os.makedirs(folder, exist_ok=True)
    for name in SOUND_NAMES:
        path = os.path.join(folder, name + ".json")
        if not os.path.exists(path) and not os.path.exists(os.path.join(folder, name + ".wav")):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(dict(DEFAULTS, **STOCK.get(name, {})), f, indent=2)
                f.write("\n")
            print(f"wrote the stock settings for {name}")
    for file in sorted(os.listdir(folder)):
        if not file.endswith(".json"):
            continue
        json_path = os.path.join(folder, file)
        wav_path = json_path[:-5] + ".wav"
        if not force and os.path.exists(wav_path) and os.path.getmtime(wav_path) >= os.path.getmtime(json_path):
            continue
        try:
            render(json_path, wav_path)
        except (OSError, ValueError) as e:
            print(f"could not render {file}: {e}")
            continue
        print(f"rendered {os.path.basename(wav_path)}")


if __name__ == "__main__":
    main(force="--force" in sys.argv)
