import json
import re
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PIPELINE = Path(__file__).parents[1].joinpath("pipeline.sh").read_text()
BUSY_CPU_TICKS = re.search(r"^MODEL_BUSY_CPU_TICKS=(\d+)$", PIPELINE, re.M).group(1)



def function(name):
    definition = PIPELINE.split(f"\n{name}() {{", 1)[1]
    return f"{name}() {{" + definition.split("\n}\n", 1)[0] + "\n}"


def model_function(seconds: int = 60, idle: int = 2) -> str:
    return f"MODEL_SECONDS={seconds}; MODEL_IDLE_SECONDS={idle}; MODEL_BUSY_CPU_TICKS={BUSY_CPU_TICKS}; MODEL_FAILURE=; SCHEMA=schema.json\n" + function("tree_ticks") + "\n" + function("model")


def controlled_demand() -> str:
    # A stub's idleness must not depend on how often a loaded scheduler samples it runnable; pids and zombies stay real for kills and reaping.
    return '''eval "real_$(declare -f tree_ticks)"
tree_ticks() { local pid state; real_tree_ticks "$1" | while read -r pid _ state; do printf '%s 0 %s\\n' "$pid" "${state/R/S}"; done; }'''


def idle_failure(seconds):
    return f"model call had no non-whitespace output and no busy child process for {seconds} s"


def model_calls(*, wall_benchmark: bool = False) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    busy_call = """codex() { timeout 6 bash -c 'while :; do :; done'; printf 'rendered\\n'; }
call busy""" if wall_benchmark else ""
    with tempfile.TemporaryDirectory() as directory:
        script = f"""set -uo pipefail
ROOT={directory}; STATE={directory}
log() {{ printf '%s\\n' "$*"; }}
{model_function(60, 3)}
{"" if wall_benchmark else controlled_demand()}
call() {{ local start=$SECONDS rc; model - <<< prompt; rc=$?; printf '%s rc=%s seconds=%s failure=%s marker=%s\\n' "$1" "$rc" "$((SECONDS - start))" "$MODEL_FAILURE" "$([ -f "$STATE/model_failed" ] && printf set || printf clear)"; }}
codex() {{ cat >/dev/null; printf 'model started\\n'; while :; do printf '\\t \\n'; sleep 0.1; done; }}
call whitespace
codex() {{ cat >/dev/null; while :; do sleep 0.1; done; }}
call silent
codex() {{ trap 'touch "$STATE/graceful_term"; exit 0' TERM; cat >/dev/null; while :; do sleep 0.1; done; }}
call graceful
printf 'graceful_term=%s\\n' "$([ -f "$STATE/graceful_term" ] && printf yes || printf no)"
codex() {{ trap '' TERM; cat >/dev/null; while :; do sleep 0.1; done; }}
call stubborn
{busy_call}
codex() {{ trap 'exit 0' TERM; bash -c 'trap "" TERM; while :; do sleep 0.1; done' & printf '%s' "$!" > "$STATE/orphan"; cat >/dev/null; while :; do sleep 0.1; done; }}
call orphaned
printf 'orphan_alive=%s\\n' "$(kill -0 "$(cat "$STATE/orphan")" 2>/dev/null && printf yes || printf no)"
MODEL_SECONDS=4; MODEL_IDLE_SECONDS=60
codex() {{ cat >/dev/null; while :; do printf 'token '; sleep 0.1; done; }}
call endless
MODEL_SECONDS=60
codex() {{ cat >/dev/null; return 3; }}
call exited
codex() {{ cat >/dev/null; printf 'done\\n'; }}
call recovered
codex() {{ cat >/dev/null; return 3; }}
call again
MODEL_IDLE_SECONDS=3
codex() {{ cat >/dev/null; while :; do sleep 0.1; done; }}
call cut
MODEL_IDLE_SECONDS=60
codex() {{ cat >/dev/null; return 3; }}
call first
call second
printf 'unreachable\\n'
"""
        result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=300)
    return result, {line.split(" ", 1)[0]: line for line in result.stdout.splitlines() if " rc=" in line}


def call_seconds(line: str) -> int:
    return int(line.split(" seconds=", 1)[1].split(" ", 1)[0])




WALL_BOUNDS = {
    "whitespace": "[3-6]", "silent": "[3-6]", "graceful": "[3-6]", "stubborn": "1[2-7]",
    "busy": "[6-8]", "orphaned": "1[2-7]", "endless": "[4-6]", "cut": "[3-6]",
}


def benchmark() -> int:
    result, calls = model_calls(wall_benchmark=True)
    misses = [calls[name] for name, bound in WALL_BOUNDS.items() if not re.search(rf" seconds={bound} ", calls[name])]
    if not re.search(r"rc=0 seconds=\d+ failure= marker=clear", calls["busy"]) or "rendered\n" not in result.stdout:
        misses.append("busy call did not complete successfully")
    print("\n".join(misses or ["model call wall times within bounds"]))
    return 1 if misses else 0


class ModelCallTest(unittest.TestCase):
    def test_tree_ticks_reads_only_the_call_tree(self) -> None:
        script = function("tree_ticks") + """
io_read() { local key value; while read -r key value; do [ "$key" = rchar: ] && READ=$value; done < "/proc/$BASHPID/io"; }
measure() { ( io_read; local before=$READ; tree_ticks "$tree" > "$1"; io_read; printf '%s\\n' "$((READ - before))" ) }
( sleep 60 & bash -c 'sleep 60 & wait' & "$PYTHON" -c 'import subprocess, threading; threading.Thread(target=subprocess.run, args=(["sleep", "60"],)).start()' & wait ) > /dev/null 2>&1 & tree=$!
until [ "$(tree_ticks "$tree" | wc -l)" -ge 6 ] || [ "$SECONDS" -ge 20 ]; do sleep 0.1; done
alone=$(measure alone.txt)
crowd=()
for _ in $(seq 256); do sleep 60 & crowd+=("$!"); done
crowded=$(measure crowded.txt)
printf 'alone=%s crowded=%s pids=%s same=%s\\n' "$alone" "$crowded" "$(wc -l < alone.txt)" "$(cmp -s <(cut -d ' ' -f 1 alone.txt | sort) <(cut -d ' ' -f 1 crowded.txt | sort) && printf yes || printf no)"
kill "${crowd[@]}" "$tree" $(cut -d ' ' -f 1 alone.txt) 2>/dev/null
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(["bash", "-c", script], cwd=directory, env={**os.environ, "PYTHON": sys.executable}, text=True, capture_output=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        fields = dict(field.split("=") for field in result.stdout.split())
        self.assertEqual(fields["pids"], "6")
        self.assertEqual(fields["same"], "yes")
        self.assertGreater(int(fields["alone"]), 0)
        self.assertLess(int(fields["crowded"]) - int(fields["alone"]), 1024)

    def test_tree_ticks_counts_cpu_the_root_reaped(self) -> None:
        script = function("tree_ticks") + """
bash -c 'bash -c "for ((i = 0; i < 300000; i++)); do :; done"; sleep 60' & root=$!
for _ in $(seq 600); do read -r pid ticks _ < <(tree_ticks "$root"); [ "$ticks" -gt 0 ] && break; sleep 0.1; done
printf 'pid=%s root=%s ticks=%s\\n' "$pid" "$root" "$ticks"
kill "$root"
"""
        result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        fields = dict(field.split("=") for field in result.stdout.split())
        self.assertEqual(fields["pid"], fields["root"])
        self.assertGreater(int(fields["ticks"]), 0)

    def test_tree_ticks_detects_demand_with_and_without_contention(self) -> None:
        cpu = str(min(os.sched_getaffinity(0)))
        burn = "while True: pass"
        sleeper = "import threading\nprint(flush=True)\nthreading.Event().wait()"
        threaded = "import threading\nthreading.Thread(target=lambda: exec('while True: pass')).start()\nprint(flush=True)\nthreading.Event().wait()"
        for loaded in (False, True):
            competitor = subprocess.Popen(["taskset", "-c", cpu, sys.executable, "-c", burn]) if loaded else None
            try:
                for name, code in (("busy", "print(flush=True)\n" + burn), ("thread", threaded), ("sleep", sleeper)):
                    with self.subTest(loaded=loaded, workload=name):
                        child = subprocess.Popen(["taskset", "-c", cpu, "nice", "-n", "19", sys.executable, "-c", code], stdout=subprocess.PIPE)
                        try:
                            child.stdout.readline()
                            deadline = time.monotonic() + 120
                            while name == "sleep" and Path(f"/proc/{child.pid}/stat").read_text().rsplit(") ", 1)[1][0] != "S" and time.monotonic() < deadline:
                                time.sleep(0.05)
                            samples = []
                            for _ in range(31):
                                result = subprocess.run(["bash", "-c", function("tree_ticks") + f"\ntree_ticks {child.pid}"], text=True, capture_output=True, check=True)
                                pid, ticks, state = result.stdout.split()
                                self.assertEqual(int(pid), child.pid)
                                stat = Path(f"/proc/{child.pid}/stat").read_text().rsplit(") ", 1)[1].split()
                                samples.append((int(stat[11]) + int(stat[12]), state))
                                if len(samples) < 31:
                                    time.sleep(0.08 + (len(samples) % 5) * 0.017)
                            growth = [samples[n + 10][0] - samples[n][0] for n in (0, 10, 20)]
                            runnable = sum(state == "R" for _, state in samples[1:])
                            print(f"demand loaded={loaded} workload={name} cpu_ticks={growth} runnable={runnable}/30", flush=True)
                            if name == "sleep":
                                self.assertLess(max(growth), int(BUSY_CPU_TICKS))
                                self.check_model_demand("".join(state for _, state in samples[1:]), idle_failure(30))
                            else:
                                self.check_model_demand("".join(state for _, state in samples[1:]), "model call exceeded its 90 s wallclock bound")
                                if loaded:
                                    self.assertLess(max(growth), int(BUSY_CPU_TICKS))
                        finally:
                            child.terminate()
                            child.wait(timeout=10)
            finally:
                if competitor is not None:
                    competitor.terminate()
                    competitor.wait(timeout=10)

    def test_model_requires_sustained_runnable_demand(self) -> None:
        for pattern, expected in (("RSSSSS", idle_failure(6)),
                                  ("RRRSSS", "model call exceeded its 18 s wallclock bound"),
                                  ("RRRRRRSSSSSS", idle_failure(6))):
            result = self.check_model_demand(pattern, expected, idle=6)
            if pattern == "RRRRRRSSSSSS":
                self.assertGreaterEqual(int(re.search(r"samples=(\d+)", result.stdout).group(1)), 12)

    def check_model_demand(self, pattern, expected, idle=None):
        idle = idle or len(pattern)
        with tempfile.TemporaryDirectory() as directory:
            script = f"""set -uo pipefail
ROOT={directory}; STATE={directory}
log() {{ printf '%s\\n' "$*"; }}
{model_function(idle * 3, idle)}
unset SECONDS; SECONDS=0
sleep() {{ command sleep 0.02; SECONDS=$((SECONDS + 1)); }}
printf 0 > "$STATE/samples"
tree_ticks() {{
  local n state pattern={pattern}
  n=$(cat "$STATE/samples"); state=${{pattern:$((n % ${{#pattern}})):1}}
  printf '%s' "$((n+1))" > "$STATE/samples"
  printf '%s 0 %s\\n' "$1" "$state"
}}
codex() {{ exec sleep 60; }}
model - <<< prompt
printf 'rc=%s failure=%s samples=%s\\n' "$?" "$MODEL_FAILURE" "$(cat "$STATE/samples")"
"""
            result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=600)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"rc=1 failure={expected}", result.stdout)
            return result

    def test_model_runnable_child_without_cpu_is_busy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            script = f"""set -uo pipefail
ROOT={directory}; STATE={directory}
log() {{ printf '%s\\n' "$*"; }}
{model_function(60, 3)}
tree_ticks() {{ printf '%s 0 S\\n9000000 0 R\\n' "$1"; }}
codex() {{ cat >/dev/null; sleep 6; printf 'rendered\\n'; }}
model - <<< prompt
printf 'rc=%s failure=%s\\n' "$?" "$MODEL_FAILURE"
"""
            result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=60)
        self.assertIn("rendered\n", result.stdout)
        self.assertIn("rc=0 failure=\n", result.stdout)

    def test_model_busy_counts_growth_per_process(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            script = f"""set -uo pipefail
ROOT={directory}; STATE={directory}
log() {{ printf '%s\\n' "$*"; }}
{model_function(60, 3)}
printf 0 > "$STATE/samples"
tree_ticks() {{ local n b; n=$(( $(cat "$STATE/samples") + 1 )); printf '%s' "$n" > "$STATE/samples"; printf '%s 0 S\\n9000000 %s\\n' "$1" "$((20 * n))"; for ((b = n; b < 12; b++)); do printf '%s 100\\n' "$((9000000 + b))"; done; }}
codex() {{ cat >/dev/null; sleep 6; printf 'rendered\\n'; }}
model - <<< prompt
printf 'rc=%s failure=%s\\n' "$?" "$MODEL_FAILURE"
"""
            result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=60)
        self.assertIn("rendered\n", result.stdout)
        self.assertIn("rc=0 failure=\n", result.stdout)

    def test_model_idle_deadline_survives_inactive_zombie(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            script = f"""set -uo pipefail
ROOT={directory}; STATE={directory}
log() {{ printf '%s\\n' "$*"; }}
{model_function(60, 3)}
codex() {{ cat >/dev/null; sleep 6; printf 'rendered\\n'; }}
tree_ticks() {{ printf '%s 0 S\\n9000000 0 Z\\n' "$1"; }}
model - <<< prompt
printf 'zombie rc=%s failure=%s\\n' "$?" "$MODEL_FAILURE"
MODEL_SECONDS=2
model - <<< prompt
printf 'bounded rc=%s failure=%s\\n' "$?" "$MODEL_FAILURE"
MODEL_SECONDS=60
tree_ticks() {{ :; }}
model - <<< prompt
printf 'finished rc=%s failure=%s\\n' "$?" "$MODEL_FAILURE"
"""
            result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=300)
        self.assertEqual(result.stdout.count("rendered\n"), 1)
        self.assertIn(f"zombie rc=1 failure={idle_failure(3)}\n", result.stdout)
        self.assertIn("finished rc=0 failure=\n", result.stdout)
        self.assertIn("bounded rc=1 failure=model call exceeded its 2 s wallclock bound\n", result.stdout)

    def test_model_call_control(self) -> None:
        result, calls = model_calls()
        idle = rf"rc=1 seconds=\d+ failure={idle_failure(3)} marker=clear"
        self.assertEqual(result.returncode, 1, result.stderr)
        for name in ("whitespace", "silent", "graceful", "cut"):
            self.assertRegex(calls[name], idle)
            self.assertGreaterEqual(call_seconds(calls[name]), 3)
        self.assertIn("graceful_term=yes\n", result.stdout)
        for name in ("stubborn", "orphaned"):
            self.assertRegex(calls[name], idle)
            self.assertGreaterEqual(call_seconds(calls[name]), 13)
        self.assertIn("orphan_alive=no\n", result.stdout)
        self.assertRegex(calls["endless"], r"rc=1 seconds=\d+ failure=model call exceeded its 4 s wallclock bound marker=clear")
        self.assertGreaterEqual(call_seconds(calls["endless"]), 4)
        self.assertRegex(calls["exited"], r"rc=1 seconds=\d+ failure=model call exited with status 3 marker=set")
        self.assertRegex(calls["recovered"], r"rc=0 seconds=\d+ failure= marker=clear")
        self.assertRegex(calls["again"], r"rc=1 seconds=\d+ failure=model call exited with status 3 marker=set")
        self.assertRegex(calls["cut"], idle)
        self.assertRegex(calls["first"], r"rc=1 seconds=\d+ failure=model call exited with status 3 marker=set")
        self.assertNotIn("second", calls)
        self.assertIn("FAIL consecutive model calls exited non-zero; last: model call exited with status 3", result.stdout)
        self.assertNotIn("unreachable", result.stdout)


STUBS = {
    "codex": r'''#!/usr/bin/env bash
root=
while [ "$#" -gt 0 ]; do
  case "$1" in
    -C) root=$2; shift ;;
    -i) images=1 ;;
    -) [ -z "${images:-}" ] || { echo "prompt marker after images" >&2; exit 64; } ;;
    -o) out=$2; shift ;;
    --output-schema) critic=1 ;;
  esac
  shift
done
prompt=$(cat)
cd "$root" || exit 9
n=$(( $(cat state/calls 2>/dev/null || echo 0) + 1 )); echo "$n" > state/calls
if [ -n "${critic:-}" ]; then
  score=$(sed -n "$(ls state/attempts | wc -l)p" "$STUB_SCORES")
  jq -n --argjson score "$score" '{score: $score, summary: "seen", corrections: ["give the chair a back \($score)"]}' > "$out"
else
  b=$(( $(ls state/builds 2>/dev/null | wc -l) + 1 )); mkdir -p state/builds
  printf '%s' "$prompt" > "state/builds/$b"
  grep -qx "$b" "$STUB_IDLE" 2>/dev/null && exit 0
  printf 'scene %s from %s\n' "$b" "$(head -c 40 scene.blend 2>/dev/null)" > scene.blend
  if grep -qx "$b" "$STUB_BROKEN" 2>/dev/null; then printf 'broken\n' >> scene.blend; fi
fi
''',
    "blender": r'''#!/usr/bin/env bash
file=$2
while [ "$1" != -- ]; do shift; done
mode=$2 out=$3
[ "$mode" = pack ] && { cp "$file" "$out"; exit 0; }
grep -q broken "$file" && { echo "scene has no camera" >&2; exit 2; }
if [ "$mode" = review ]; then
  mkdir -p "$out"; for v in photo orbit-1 orbit-2 orbit-3 relight-a relight-b; do cp "$file" "$out/$v.png"; done
else
  mkdir -p "$out/orbit" "$out/relight"; cp "$file" "$out/orbit/0000.png"; cp "$file" "$out/relight/0000.png"
fi
''',
    "nix-shell": '#!/usr/bin/env bash\nwhile [ "$1" != --run ]; do shift; done\nexec bash -c "$2"\n',
    "ffmpeg": '#!/usr/bin/env bash\nfor last; do :; done\nprintf video > "$last"\n',
}


class DriverTest(unittest.TestCase):
    def run_pipeline(self, directory: Path, scores: list[int], broken: list[int] = (), idle: list[int] = (), photo: str = "photo") -> subprocess.CompletedProcess[str]:
        stubs = directory / "bin"
        stubs.mkdir(exist_ok=True)
        for name, body in STUBS.items():
            (stubs / name).write_text(body)
            (stubs / name).chmod(0o755)
        (directory / "scores").write_text("".join(f"{s}\n" for s in scores))
        (directory / "broken").write_text("".join(f"{b}\n" for b in broken))
        (directory / "idle").write_text("".join(f"{b}\n" for b in idle))
        (directory / "photo.jpg").write_text(photo)
        env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "PHOTO_TO_SCENE_ROOT": str(directory / "work"),
               "PHOTO_TO_SCENE_BLENDER": str(stubs / "blender"), "STUB_SCORES": str(directory / "scores"), "STUB_BROKEN": str(directory / "broken"), "STUB_IDLE": str(directory / "idle")}
        return subprocess.run([str(Path(__file__).parents[1] / "pipeline.sh"), str(directory / "photo.jpg")], env=env, text=True, capture_output=True, timeout=120)

    def test_retry_carries_corrections_and_a_pass_finishes_with_clips(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            result = self.run_pipeline(directory, [5, 9, 3])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            work = directory / "work"
            builds = sorted((work / "state" / "builds").iterdir())
            self.assertEqual(len(builds), 2)
            self.assertIn("give the chair a back 5", builds[1].read_text())
            self.assertIn("input/reference.jpg", builds[0].read_text())
            self.assertTrue((work / "final" / "scene.blend").read_text().startswith("scene 2 from scene 1"))
            self.assertEqual(json.loads((work / "final" / "verdict.json").read_text())["score"], 9)
            for clip in ("orbit", "relight"):
                self.assertEqual((work / "final" / f"{clip}.mp4").read_text(), "video")
            rerun = self.run_pipeline(directory, [5, 9, 3])
            self.assertEqual(rerun.returncode, 0, rerun.stdout + rerun.stderr)
            self.assertIn("DONE final clips already rendered", rerun.stdout)
            self.assertEqual(len(list((work / "state" / "builds").iterdir())), 2)
            other = self.run_pipeline(directory, [5, 9, 3], photo="another photo")
            self.assertEqual(other.returncode, 1)
            self.assertIn("different photograph", other.stderr)

    def test_unrenderable_scene_scores_zero_and_the_best_attempt_is_kept(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            result = self.run_pipeline(directory, [7, 0, 6], broken=[2])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            state = directory / "work" / "state"
            failed = json.loads((state / "attempts" / "2" / "verdict.json").read_text())
            self.assertEqual(failed["score"], 0)
            self.assertIn("scene has no camera", failed["corrections"][0])
            third = (state / "builds" / "3").read_text()
            self.assertIn("give the chair a back 7", third)
            self.assertTrue((directory / "work" / "final" / "scene.blend").read_text().startswith("scene 1 from"))
            self.assertIn("FINAL attempt=1 score=7", result.stdout)

    def test_a_build_that_saves_nothing_new_fails_and_a_tie_keeps_the_earlier_scene(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            result = self.run_pipeline(directory, [6, 0, 6], idle=[2])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            state = directory / "work" / "state"
            idle = json.loads((state / "attempts" / "2" / "verdict.json").read_text())
            self.assertEqual(idle["score"], 0)
            self.assertIn("saved no new scene.blend", idle["corrections"][0])
            self.assertFalse((state / "attempts" / "2" / "review").exists())
            self.assertIn("FINAL attempt=1 score=6", result.stdout)

    def test_no_renderable_attempt_stops_the_run_by_name(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            result = self.run_pipeline(directory, [0, 0, 0], broken=[1, 2, 3])
            self.assertEqual(result.returncode, 1)
            self.assertIn("FAIL no attempt produced a scene the driver could render", result.stdout)
            self.assertFalse((directory / "work" / "final" / "orbit.mp4").exists())


if __name__ == "__main__":
    if sys.argv[1:] == ["benchmark"]:
        sys.exit(benchmark())
    unittest.main()
