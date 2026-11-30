# 各 hop 在 source lib/common.sh 且 load_env 之后 source 本文件。
# p2/01 里选「否」会写下 skip 文件。后面的升级读到它就不再检查包内冻结。
# 选「是」会删掉这个文件，升级仍要求 p2/01 的完整冻结。

pack_freeze_skip_file() {
  printf '%s\n' "${LOG_DIR}/p2/skip-pack-freeze.txt"
}

remember_skip_pack_freeze() {
  mkdir -p "${LOG_DIR}/p2"
  date '+%Y-%m-%d %H:%M:%S' >"$(pack_freeze_skip_file)"
}

forget_skip_pack_freeze() {
  rm -f "$(pack_freeze_skip_file)"
}

# 返回 0：做本机备份。返回 1：跳过。
# 交互时从 /dev/tty 读。无人值守用 LOCAL_BACKUP=yes 或 LOCAL_BACKUP=no，只加在这一条命令上。
choose_local_backup() {
  local answer="${LOCAL_BACKUP:-}"
  if [[ -z "${answer}" ]]; then
    [[ -r /dev/tty ]] || die "当前没有交互终端。本机备份请 LOCAL_BACKUP=yes，跳过请 LOCAL_BACKUP=no。"
    while true; do
      printf '%s\n' \
        "是否在本机做升级前备份？" \
        "  是：停写并拷走 MySQL、MinIO、Milvus、ES、etcd，然后按手册继续跑升级命令。" \
        "  否：不做本机备份，直接继续升级。后面的升级命令不用再加参数。还原用你们自己的备份。" \
        "请输入 是 或 否：" >/dev/tty
      IFS= read -r answer </dev/tty || die "没有读到选择"
      case "${answer}" in
        是|y|Y|yes|YES|否|n|N|no|NO) break ;;
        *) printf '%s\n' "请输入 是 或 否。" >/dev/tty ;;
      esac
    done
  fi
  case "${answer}" in
    是|y|Y|yes|YES) return 0 ;;
    否|n|N|no|NO) return 1 ;;
    *) die "LOCAL_BACKUP 只能是 yes 或 no，当前是 ${answer}" ;;
  esac
}

require_pack_freeze_or_external_backup() {
  local skip=""
  if [[ -n "${LOG_DIR:-}" ]]; then
    skip="$(pack_freeze_skip_file)"
  fi
  if [[ -n "${skip}" && -f "${skip}" ]]; then
    log "p2/01 已选择不做本机备份（${skip}）。p2/90-rollback.sh 只能还原 p2/01 留下的备份。"
    return 0
  fi
  require_complete_p2_freeze
}
