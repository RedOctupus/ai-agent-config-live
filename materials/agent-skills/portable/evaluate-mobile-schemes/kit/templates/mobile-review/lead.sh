# mobile-sop:v3.2.0:shell
# Source after setting MOBILE_REVIEW_PROJECT, D and R in the lead environment.
review_mobile() {
    if [ "${1-}" = init ]; then
        if [ ! -f "$D/review_attention.py" ] || [ ! -f "$D/review_technical.py" ] ||
           ! grep -Fqx 'RELEASE="3.2.0"' "$D/review_technical.py"; then
            printf '%s\n' 'v3 派单与安装不符，请主会话核对配套 SOP。' >&2
            return 2
        fi
        shift
        python3 -B "$D/deliver_mobile.py" review --root "$R" init --flow enforce "$@"
    elif [ "${1-}" = report ]; then
        python3 -B "$MOBILE_REVIEW_PROJECT/scripts/review_help.py" "$R" "$@"
    else
        python3 -B "$D/deliver_mobile.py" review --root "$R" "$@"
    fi
}
