# mobile-sop:v3.3.1:route
# Re-source an existing environment without migrating its workspace.
mobile_review_route() {
    local choice
    unset MOBILE_REVIEW_ARCHIVE
    if [ -f "${R-}/review/state.json" ]; then
        choice="$(python3 -B - "$R" "$MOBILE_REVIEW_PROJECT" "$1" <<'PY'
import hashlib, json, subprocess, sys
from pathlib import Path
root,project,role=sys.argv[1:]
p=Path(root)/"review"
raw=(p/"state.json").read_bytes()
if hashlib.sha256(raw).hexdigest()!=(p/"state.sha256").read_text().strip():
    sys.exit("开工记录有误，请核 SOP")
s=json.loads(raw)
if s["root"]!=root:
    sys.exit("本单路径有误，请核 SOP")
if s.get("workflow_release")!="3.3.1":
    row=json.loads(subprocess.check_output([sys.executable,"-B",Path(project)/"scripts/mobile_skill_release.py",
                                          "sop","--root",root]))
    if row["project"]==project or not row.get(role):
        sys.exit("旧单须使用开工 SOP")
    print(row[role])
PY
)" || return 2
        if [ -n "$choice" ]; then
            MOBILE_REVIEW_ARCHIVE="$choice"
            export MOBILE_REVIEW_PROJECT="${choice%/templates/mobile-review/*}"
            export D="$MOBILE_REVIEW_PROJECT/skills/evaluate-mobile-schemes/scripts"
            return 0
        fi
    fi
    # Guard direct interactive commands in this review shell. Python scripts run under sandbox_init.
    adb() { printf '%s\n' '本单通过受管入口操作 Android。用 launch、act 或 script。' >&2; return 2; }
    hdc() { printf '%s\n' '本单通过受管入口操作鸿蒙。用 act 或 script。' >&2; return 2; }
}
