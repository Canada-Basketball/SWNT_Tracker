#!/usr/bin/env bash
# Prints the id of a Daily refresh run that really sent today's email (Toronto date), or nothing.
# Usage: ./email_sent_today.sh "Send daily email" [run id to ignore]     (or "Send Canadians email")
# A step counts only if it succeeded and was not a scheduled run before 10am Toronto: those exited early
# without sending (the old guard, used until Dec 3, 2026, still marked the step as success).
step=$1; ignore=${2:-0}; repo=${GITHUB_REPOSITORY:-Canada-Basketball/SWNT_Tracker}
today=$(TZ=America/Toronto date +%F)
for row in $(gh api "repos/$repo/actions/workflows/daily.yml/runs?per_page=30" \
    --jq ".workflow_runs[] | select(.id != $ignore) | \"\(.id),\(.created_at),\(.event)\""); do
  IFS=, read -r id created event <<< "$row"
  [ "$(TZ=America/Toronto date -d "$created" +%F)" = "$today" ] || continue
  for started in $(gh api "repos/$repo/actions/runs/$id/jobs" \
      --jq ".jobs[].steps[] | select(.name == \"$step\" and .conclusion == \"success\") | .started_at"); do
    if [ "$event" = schedule ] && [ "$(TZ=America/Toronto date -d "$started" +%-H)" -lt 10 ]; then continue; fi
    echo "$id"; exit 0
  done
done
