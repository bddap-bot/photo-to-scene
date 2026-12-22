#!/usr/bin/env bash
set -uo pipefail
PIPELINE_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(realpath -m "${PHOTO_TO_SCENE_ROOT:-$PWD/work}")
SOURCE=$(realpath -e "${1:?usage: pipeline.sh PHOTO}") || exit 1
STATE="$ROOT/state"
PROMPTS="$PIPELINE_DIR/prompts"
SCHEMA="$PIPELINE_DIR/verdict.schema.json"
INPUT="input/reference.${SOURCE##*.}"
ATTEMPTS=3
PASS_SCORE=8
BUILD_SECONDS=5400
CRITIC_SECONDS=1200
MODEL_SECONDS=$BUILD_SECONDS
MODEL_IDLE_SECONDS=1500
MODEL_BUSY_CPU_TICKS=10
MODEL_FAILURE=
mkdir -p "$ROOT/input" "$STATE/attempts" "$ROOT/final"
if [ -f "$ROOT/$INPUT" ]; then
  cmp -s "$SOURCE" "$ROOT/$INPUT" || { printf 'pipeline.sh: %s already holds a different photograph\n' "$ROOT" >&2; exit 1; }
else
  cp "$SOURCE" "$ROOT/$INPUT"
fi
log() { printf '%s %s\n' "$(date -Is)" "$*" | tee -a "$ROOT/log.md"; }
timing() { printf '%s\t%s\n' "$1" "$2" >> "$STATE/timings.tsv"; }
blender() {
  if [ -n "${PHOTO_TO_SCENE_BLENDER:-}" ]; then $PHOTO_TO_SCENE_BLENDER "$@"
  else nix-shell -p blender --run "$(printf '%q ' blender "$@")"; fi
}
views() { blender -b "$1" --python-exit-code 1 --python "$PIPELINE_DIR/tools/views.py" -- "${@:2}"; }
views_command() {
  local args
  args=$(printf '%q ' -b scene.blend --python-exit-code 1 --python "$PIPELINE_DIR/tools/views.py" -- review state/preview)
  if [ -n "${PHOTO_TO_SCENE_BLENDER:-}" ]; then printf '%s %s' "$PHOTO_TO_SCENE_BLENDER" "$args"
  else printf 'nix-shell -p blender --run %q' "blender $args"; fi
}
tree_ticks() {
  local -a queue=("$1") children stat
  local pid child task line ticks state
  while [ "${#queue[@]}" -gt 0 ]; do
    pid=${queue[0]}
    queue=("${queue[@]:1}")
    { read -r line < "/proc/$pid/stat"; } 2>/dev/null || continue
    read -ra stat <<< "${line##*) }"
    ticks=$((stat[13] + stat[14]))
    [ "$pid" = "$1" ] || ticks=$((ticks + stat[11] + stat[12]))
    state=${stat[0]}
    for task in /proc/"$pid"/task/*; do
      { read -r line < "$task/stat"; } 2>/dev/null && {
        read -ra stat <<< "${line##*) }"
        [ "${stat[0]}" != R ] || state=R
      }
      children=()
      { read -ra children < "$task/children"; } 2>/dev/null
      for child in "${children[@]}"; do
        { read -r line < "/proc/$child/stat"; } 2>/dev/null || continue
        read -ra stat <<< "${line##*) }"
        [ "${stat[1]}" != "$pid" ] || queue+=("$child")
      done
    done
    printf '%s %s %s\n' "$pid" "$ticks" "$state"
  done
}
model() {
  local log="$STATE/model.log" pid echo_pid rc start=$SECONDS last=$SECONDS scanned=0 size grown child child_ticks child_state root_state stopped=
  local samples=0 runnable=0 active busy
  local -A before=() now=()
  local -a victims=()
  MODEL_FAILURE=
  : > "$log"
  codex exec --ephemeral --skip-git-repo-check --dangerously-bypass-approvals-and-sandbox -C "$ROOT" "$@" <&0 >> "$log" 2>&1 &
  pid=$!
  tail -c +1 -f --pid="$pid" "$log" &
  echo_pid=$!
  while sleep 1; kill -0 "$pid" 2>/dev/null || { [ -n "$stopped" ] && [ $((SECONDS - stopped)) -lt 20 ] && kill -0 "${victims[@]}" 2>/dev/null; }; do
    busy=0
    size=$(stat -c %s "$log")
    [ "$size" -gt "$scanned" ] && [ "$(tail -c "+$((scanned + 1))" "$log" | head -c "$((size - scanned))" | tr -d '[:space:]' | wc -c)" -gt 0 ] && busy=1
    scanned=$size
    grown=0
    active=0
    root_state=
    now=()
    while read -r child child_ticks child_state; do
      [ "$child_state" != R ] || active=1
      now[$child]=$child_ticks
      grown=$((grown + child_ticks - ${before[$child]:-0}))
      [ "$child" != "$pid" ] || root_state=$child_state
    done < <(tree_ticks "$pid")
    [ "$grown" -ge "$MODEL_BUSY_CPU_TICKS" ] && busy=1
    samples=$((samples + 1))
    runnable=$((runnable + active))
    if [ "$busy" -eq 1 ] || { [ $((SECONDS - last)) -ge "$MODEL_IDLE_SECONDS" ] && [ $((runnable * 2)) -ge "$samples" ]; }; then
      last=$SECONDS; samples=0; runnable=0
    fi
    before=()
    for child in "${!now[@]}"; do before[$child]=${now[$child]}; done
    if [ -n "$stopped" ]; then [ $((SECONDS - stopped)) -lt 10 ] || kill -KILL "${victims[@]}" 2>/dev/null; continue; fi
    [ -n "$root_state" ] && [ "$root_state" != Z ] || continue
    if [ $((SECONDS - start)) -ge "$MODEL_SECONDS" ]; then MODEL_FAILURE="model call exceeded its $MODEL_SECONDS s wallclock bound"
    elif [ $((SECONDS - last)) -ge "$MODEL_IDLE_SECONDS" ]; then MODEL_FAILURE="model call had no non-whitespace output and no busy child process for $MODEL_IDLE_SECONDS s"
    else continue; fi
    stopped=$SECONDS
    mapfile -t victims < <(tree_ticks "$pid" | cut -d ' ' -f 1)
    kill -TERM "${victims[@]}" 2>/dev/null
  done
  wait "$pid"
  rc=$?
  wait "$echo_pid"
  if [ -z "$stopped" ] && [ "$rc" -ne 0 ]; then
    MODEL_FAILURE="model call exited with status $rc"
    if [ -f "$STATE/model_failed" ]; then log "FAIL consecutive model calls exited non-zero; last: $MODEL_FAILURE"; exit 1; fi
    printf '%s\n' "$MODEL_FAILURE" > "$STATE/model_failed"
  else
    rm -f "$STATE/model_failed"
    [ -n "$stopped" ] || return 0
  fi
  log "MODEL CALL FAILED $MODEL_FAILURE"
  return 1
}
failed_verdict() { jq -n --arg why "$2" '{score: 0, summary: $why, corrections: [$why]}' > "$1"; }
score_of() { jq -r '.score // 0' "$1" 2>/dev/null || printf 0; }
best_attempt() {
  local n best='' top=-1 score
  for ((n=1; n<=ATTEMPTS; n++)); do
    [ -f "$STATE/attempts/$n/review/relight-b.png" ] && [ -f "$STATE/attempts/$n/verdict.json" ] || continue
    score=$(score_of "$STATE/attempts/$n/verdict.json")
    [ "$score" -le "$top" ] || { top=$score; best=$n; }
  done
  printf '%s' "$best"
}
attempt() {
  local n=$1 dir="$STATE/attempts/$1" start=$SECONDS previous feedback=
  previous=$(best_attempt)
  if [ -n "$previous" ]; then
    cp "$STATE/attempts/$previous/scene.blend" "$ROOT/scene.blend"
    feedback=$(jq -r '"A fresh critic scored the saved scene.blend \(.score)/10: \(.summary)\nCorrections, most important first:\n" + (.corrections | map("- " + .) | join("\n"))' "$STATE/attempts/$previous/verdict.json")
  fi
  rm -rf "$dir"
  mkdir -p "$dir"
  log "BUILD attempt=$n"
  MODEL_SECONDS=$BUILD_SECONDS
  model - -i "$ROOT/$INPUT" < <(cat "$PROMPTS/builder.md"; printf '\nThe photograph is %s. Preview the review renders with:\n%s\n' "$INPUT" "$(views_command)"; [ -z "$feedback" ] || printf '\n%s\n' "$feedback")
  timing "build $n" $((SECONDS - start))
  if [ ! -f "$ROOT/scene.blend" ] || { [ -n "$previous" ] && cmp -s "$ROOT/scene.blend" "$STATE/attempts/$previous/scene.blend"; }; then
    failed_verdict "$dir/verdict.json" "the build saved no new scene.blend at the run root${MODEL_FAILURE:+; $MODEL_FAILURE}"
    return
  fi
  start=$SECONDS
  if ! { views "$ROOT/scene.blend" pack "$dir/scene.blend" && views "$dir/scene.blend" review "$dir/review"; } > "$dir/views.log" 2>&1; then
    failed_verdict "$dir/verdict.json" "the driver could not render scene.blend: $(tail -c 1500 "$dir/views.log")"
    timing "review renders $n" $((SECONDS - start))
    return
  fi
  timing "review renders $n" $((SECONDS - start))
  start=$SECONDS
  MODEL_SECONDS=$CRITIC_SECONDS
  model --output-schema "$SCHEMA" -o "$dir/verdict.json" - -i "$ROOT/$INPUT" "$dir/review/photo.png" "$dir/review/orbit-1.png" "$dir/review/orbit-2.png" "$dir/review/orbit-3.png" "$dir/review/relight-a.png" "$dir/review/relight-b.png" < "$PROMPTS/critic.md"
  timing "critic $n" $((SECONDS - start))
  if [ -n "$MODEL_FAILURE" ] || ! jq -e '.score | numbers' "$dir/verdict.json" > /dev/null 2>&1; then failed_verdict "$dir/verdict.json" "the critic returned no verdict${MODEL_FAILURE:+: $MODEL_FAILURE}"; fi
}
encode() { nix-shell -p ffmpeg --run "$(printf '%q ' ffmpeg -y -loglevel error -framerate 30 -i "$1/%04d.png" -c:v libx264 -crf 16 -preset slow -pix_fmt yuv420p "$2")"; }

for ((n=1; n<=ATTEMPTS; n++)); do
  if [ ! -f "$STATE/attempts/$n/verdict.json" ]; then
    attempt "$n"
    [ ! -f "$STATE/model_failed" ] || [ -n "$(best_attempt)" ] || { log "FAIL the model service is unreachable: $(cat "$STATE/model_failed")"; exit 1; }
  fi
  score=$(score_of "$STATE/attempts/$n/verdict.json")
  log "SCORE attempt=$n score=$score"
  [ "$score" -lt "$PASS_SCORE" ] || break
done
best=$(best_attempt)
[ -n "$best" ] || { log "FAIL no attempt produced a scene the driver could render"; exit 1; }
cp "$STATE/attempts/$best/scene.blend" "$STATE/attempts/$best/verdict.json" "$ROOT/final/"
log "FINAL attempt=$best score=$(score_of "$ROOT/final/verdict.json")"
start=$SECONDS
[ -f "$ROOT/final/orbit.mp4" ] && [ -f "$ROOT/final/relight.mp4" ] && { log "DONE final clips already rendered"; exit 0; }
views "$ROOT/final/scene.blend" clips "$STATE/clips" --long-side 1920 --samples 64 > "$STATE/clips.log" 2>&1 || { log "FAIL clip render: $(tail -c 1500 "$STATE/clips.log")"; exit 1; }
for clip in orbit relight; do
  if ! { encode "$STATE/clips/$clip" "$STATE/clips/$clip.mp4" && mv "$STATE/clips/$clip.mp4" "$ROOT/final/"; }; then log "FAIL $clip encoding"; exit 1; fi
done
timing clips $((SECONDS - start))
log "DONE final/scene.blend final/orbit.mp4 final/relight.mp4"
