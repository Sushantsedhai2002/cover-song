"""Stand-in for cover.py: same CLI, prints the log lines the worker maps to stages, writes an MP3."""
import argparse
import subprocess

parser = argparse.ArgumentParser()
for flag in ("--song", "--voice", "--out", "--run-dir", "--vocal-source", "--reverb", "--mp3-bitrate"):
    parser.add_argument(flag)
args = parser.parse_args()
print("[cover] $ python cover.py --_sep model song.wav", flush=True)
print("[cover] $ python ../vc_batch.py jobs.json", flush=True)
print("[cover] post-effects level match vs original vocals", flush=True)
subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", args.voice, "-t", "3",
                "-b:a", "128k", args.out], check=True)
