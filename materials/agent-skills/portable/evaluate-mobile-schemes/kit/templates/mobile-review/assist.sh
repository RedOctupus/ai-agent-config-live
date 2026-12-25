# mobile-sop:v3.3.1:assistant_shell
if [ -n "${MOBILE_REVIEW_PROJECT-}" ]; then
    . "$MOBILE_REVIEW_PROJECT/templates/mobile-review/route.sh" || return 2
    mobile_review_route assistant_shell || return 2
    if [ -n "${MOBILE_REVIEW_ARCHIVE-}" ]; then
        . "$MOBILE_REVIEW_ARCHIVE" || return 2
        return 0
    fi
fi
# Source in the assistant's environment with D and R set to this assignment.
assist() {
    local verb="${1-}" original
    if [ -z "$verb" ] || [ -z "${R-}" ] || [ -z "${D-}" ]; then
        printf '%s\n' '请在本单助手环境设置 D、R 并指定子命令。' >&2
        return 2
    fi
    shift
    case "$verb" in
        wait|accept|answer|queue|inspect|observe|audit|sweep|method|explore|launch|frames|readback|supplement)
            original="$(python3 -B -c '
from pathlib import Path
import json, sys
root=Path(sys.argv[1])
contact=root.parent/".mobile-contacts"/(root.name+".json")
try:
    if root.resolve()!=root or contact.resolve()!=contact:
        raise ValueError()
    row=json.loads(contact.read_text())
    thread=row["threadId"]
    if row["root"]!=str(root) or not isinstance(thread,str) or not thread.strip():
        raise ValueError()
    print(thread)
except (OSError, ValueError, KeyError, TypeError, RuntimeError):
    sys.exit("缺少本单原助手联络回执或路径不符，请主会话核实。")
' "$R")" || return 2
            set -- "$@" --thread "$original" ;;
    esac
    python3 -B "$D/review_support.py" --root "$R" "$verb" "$@"
}
