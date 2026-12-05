# Kill council members that stopped working. Source it in an async bash job:
#   source "$(realpath skill://council/scripts/watch.sh)" <id>...
# A member is killed when its model-request count (`N req` in proc://<id>) has
# not changed for STALL seconds, or when it is the last one running and has run
# twice as long as the slowest member that finished. A member leaves the watch
# only when its status shows it ended (or reads empty twice in a row); a kill is
# resent every poll until then. Returns once none runs, or with status 1 when a
# member still runs after KILL_TRIES kills, so the chair's `wait` returns.
# STALL defaults to 300: healthy members never went 281 s without a request.
# COUNCIL_PROC replaces `proc:/` (tests point it at a directory of status files).
council_watch() {
	local stall=${STALL:-300} poll=${POLL:-15} tries=${KILL_TRIES:-3} proc=${COUNCIL_PROC:-proc:/}
	local start=$SECONDS slowest=0 id line
	local -A req since missed why sent
	local -a run=("$@") still live
	for id in "${run[@]}"; do
		req[$id]=-1
		since[$id]=$SECONDS
		missed[$id]=0
	done
	while ((${#run[@]})); do
		sleep "$poll"
		still=()
		for id in "${run[@]}"; do
			line=$(head -n1 "$proc/$id" 2>/dev/null)
			if [[ -z $line ]] && ((++missed[$id] < 2)); then
				still+=("$id")
				continue
			fi
			if [[ $line != *" — running — "* ]]; then
				if [[ -n ${why[$id]} ]]; then
					echo "$id stopped"
				else
					slowest=$((SECONDS - start))
					echo "$id finished after ${slowest}s"
				fi
				continue
			fi
			missed[$id]=0
			if [[ $line =~ ([0-9]+)\ req ]] && ((BASH_REMATCH[1] != req[$id])); then
				req[$id]=${BASH_REMATCH[1]}
				since[$id]=$SECONDS
			fi
			if [[ -z ${why[$id]} ]] && ((SECONDS - since[$id] >= stall)); then
				why[$id]="no new model request in ${stall}s"
			fi
			still+=("$id")
		done
		run=("${still[@]}")
		live=()
		for id in "${run[@]}"; do
			[[ -n ${why[$id]} ]] || live+=("$id")
		done
		if ((${#live[@]} == 1 && slowest > 0 && SECONDS - start >= 2 * slowest)); then
			why[${live[0]}]="still running at $((SECONDS - start))s, twice the slowest finished member"
		fi
		for id in "${run[@]}"; do
			[[ -n ${why[$id]} ]] || continue
			# omp's shell exits 0 even when the kill fails; only the status proves it.
			if ((sent[$id]++ >= tries)); then
				echo "$id still running after $tries kills; still running: ${run[*]}"
				return 1
			fi
			: 2>/dev/null >"$proc/$id/kill"
			((sent[$id] > 1)) || echo "$id killed: ${why[$id]}"
		done
	done
}
council_watch "$@"
