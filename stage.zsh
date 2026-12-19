# Source in interactive Rex zsh shells. The socket exists only for one ZLE prompt.
[[ -o interactive && -n ${REX_BLOCK:-} && $REX_BLOCK == block:* &&
   $REX_BLOCK != *[^a-zA-Z0-9:-]* ]] || return 0
(( ${+functions[_rex_ai_begin]} )) && return 0
zmodload zsh/net/socket && zmodload zsh/stat || return 0
autoload -Uz add-zle-hook-widget

_rex_ai_receive() {
  emulate -L zsh
  local peer message reply=busy
  zsocket -a "$1" || return
  peer=$REPLY
  {
    if IFS= read -r -t 0.3 -u "$peer" message &&
       [[ $CONTEXT == start && -z $BUFFER && -z $PREBUFFER &&
          ( $KEYMAP == main || $KEYMAP == emacs || $KEYMAP == viins ) ]] &&
       (( ! PENDING )); then
      if [[ $message == probe ]]; then
        reply=$_rex_ai_token
      elif [[ $message == "$_rex_ai_token "* ]]; then
        local cmd=${message#* }
        if [[ -n $cmd && $cmd != *[[:cntrl:]]* ]] && (( ${#cmd} <= 2048 )); then
          BUFFER=$cmd
          CURSOR=${#BUFFER}
          reply=staged
          zle -R
        fi
      fi
    fi
    print -ru "$peer" -- "$reply"
  } always {
    exec {peer}>&-
  }
}

_rex_ai_begin() {
  emulate -L zsh
  [[ $CONTEXT == start ]] || return 0
  local dir=/tmp/rex-ai-$EUID
  local -A st
  [[ -e $dir ]] || command mkdir -m 700 -- "$dir" 2>/dev/null
  [[ ! -L $dir && -d $dir && -O $dir ]] && zstat -H st "$dir" &&
    (( (st[mode] & 8#777) == 8#700 )) || return 0
  typeset -g _rex_ai_path=$dir/$REX_BLOCK
  [[ ! -e $_rex_ai_path ]] || return 0
  zsocket -l "$_rex_ai_path" 2>/dev/null || return 0
  typeset -g _rex_ai_fd=$REPLY _rex_ai_token=$$.$RANDOM.$RANDOM.$((++_rex_ai_serial))
  zle -F -w "$_rex_ai_fd" _rex_ai_receive
}

_rex_ai_end() {
  emulate -L zsh
  [[ -n ${_rex_ai_fd:-} ]] || return 0
  zle -F "$_rex_ai_fd"
  exec {_rex_ai_fd}>&-
  command rm -f -- "$_rex_ai_path"
  unset _rex_ai_fd _rex_ai_token
}

zle -N _rex_ai_receive
add-zle-hook-widget line-init _rex_ai_begin
add-zle-hook-widget line-finish _rex_ai_end
