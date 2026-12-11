# Sourced by run.sh. WeSep-style --name value options; CLI wins over --conf.
# Read configs first, in command-line order. Treat values as single arguments.
args=("$@")
for ((i=0; i<${#args[@]}; i+=2)); do
    case "${args[i]}" in
        -h|--help) printf '%s\n' "$help_message"; exit 0 ;;
        --conf)
            conf_file=${args[i+1]:-}
            [[ -f $conf_file && -r $conf_file ]] || { echo "Missing --conf file: $conf_file" >&2; exit 2; }
            if [[ $conf_file != */* ]]; then conf_file="./$conf_file"; fi
            . "$conf_file"
            ;;
    esac
done

while (($#)); do
    [[ $1 == --* && $# -ge 2 ]] || { echo "Expected --name value, got: $1" >&2; exit 2; }
    option=${1#--}
    option=${option//-/_}
    case "$option" in
        conf) ;;
        stage|stop_stage|exp_dir|seeds_dir|cases_dir|text_output|live_dir|theme|count|buckets|db|resume|case_id|delegation_mode|qwen_agent_config|timeout|trigger_wait|final_wait|python|metrics_config|scores_dir)
            printf -v "$option" '%s' "$2"
            ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift 2
done
