#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Read the complete script before Git can replace this file during the update.
if [[ -z "${XUCHUAN_UPDATE_ROOT:-}" ]]; then
  XUCHUAN_UPDATE_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
  export XUCHUAN_UPDATE_ROOT
  exec bash -c "$(cat -- "$XUCHUAN_UPDATE_ROOT/一键更新.sh")" -- "$@"
fi
PROJECT_DIR="$XUCHUAN_UPDATE_ROOT"
cd -- "$PROJECT_DIR"
fail() { printf '更新未完成：%s\n' "$1" >&2; exit 1; }
if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
  cat <<'EOF'
用法：./一键更新.sh
从 origin 拉取当前分支的快进更新，构建镜像，停写并备份，然后迁移和启动。
服务器源码必须没有本地修改。首次部署请使用 ./一键部署.sh。
备份默认存入 runtime/backups；可用 BACKUP_ROOT=/受控备份路径 指定目录。
更新期间会短暂停服。失败不会自动降级数据库或删除数据卷。
EOF
  exit 0
fi
[[ $# == 0 ]] || fail '不支持此参数；使用 --help 查看说明'
printf 'XUCHUAN_UPDATE_PHASE=prepare\n'
for command_name in git docker flock tar gzip sha256sum; do
  command -v "$command_name" >/dev/null || fail "缺少命令：$command_name"
done
[[ -f .env ]] || fail '尚未部署或 .env 丢失，请先确认原配置'
[[ "$(git rev-parse --show-toplevel)" == "$PROJECT_DIR" ]] || fail '请在独立 Git 克隆目录运行'
[[ -z "$(git status --porcelain)" ]] || fail '存在本地修改或未跟踪文件；请先处理，脚本不会覆盖'
mkdir -p runtime/deployment
exec 9>runtime/deployment/update.lock
flock -n 9 || fail '另一个更新进程正在运行'
BRANCH="$(git symbolic-ref --quiet --short HEAD)" || fail '当前为 detached HEAD，请切换到发布分支'
if [[ -n "${XUCHUAN_UPDATE_BRANCH:-}" ]]; then
  [[ "$BRANCH" == "$XUCHUAN_UPDATE_BRANCH" ]] || fail '当前分支与网页更新配置不一致'
fi
COMPOSE=(docker compose --env-file "$PROJECT_DIR/.env" -f "$PROJECT_DIR/compose.yaml")
"${COMPOSE[@]}" config --quiet
docker info >/dev/null
bash ./一键部署.sh --check

PREVIOUS_COMMIT="$(git rev-parse HEAD)"
DEPLOYED_COMMIT="$PREVIOUS_COMMIT"
if [[ -f runtime/deployment/commit ]]; then
  DEPLOYED_COMMIT="$(cat runtime/deployment/commit)"
  git cat-file -e "$DEPLOYED_COMMIT^{commit}" || fail '无法找到上次部署的代码版本'
fi
git fetch origin "$BRANCH"
TARGET_COMMIT="$(git rev-parse FETCH_HEAD)"
if [[ -n "${XUCHUAN_UPDATE_TARGET:-}" ]]; then
  [[ "$TARGET_COMMIT" == "$XUCHUAN_UPDATE_TARGET" ]] || fail '远程版本已变化，请在网页重新检查并确认更新'
fi
git merge-base --is-ancestor "$PREVIOUS_COMMIT" "$TARGET_COMMIT" \
  || fail '本地分支与远程分叉；请人工处理，不会强制重置'
API_CONTAINER="$("${COMPOSE[@]}" ps -q api)"
[[ -n "$API_CONTAINER" ]] || fail 'API 未运行；请检查当前部署后再更新'
BACKUP_ROOT="${BACKUP_ROOT:-$PROJECT_DIR/runtime/backups}"
mkdir -p -- "$BACKUP_ROOT"
BACKUP_ROOT="$(cd -- "$BACKUP_ROOT" && pwd)"
BACKUP_DIR="$(mktemp -d "$BACKUP_ROOT/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
# 记录实际运行容器的版本，不能只依赖上一次失败后可能已前移的 Git HEAD。
printf '%s\n' "$PREVIOUS_COMMIT" > "$BACKUP_DIR/source-commit.txt"
if [[ -f runtime/deployment/commit ]]; then
  cp runtime/deployment/commit "$BACKUP_DIR/deployed-commit.txt"
fi
"${COMPOSE[@]}" images --format json > "$BACKUP_DIR/images.json"
"${COMPOSE[@]}" exec -T api alembic -c backend/alembic.ini current > "$BACKUP_DIR/alembic-current.txt"
git archive "$DEPLOYED_COMMIT" | gzip > "$BACKUP_DIR/source.tar.gz"
install -m 600 .env "$BACKUP_DIR/environment.env"

PHASE=prepare
on_exit() {
  local status=$?
  if ((status != 0)); then
    printf '\n更新失败，阶段：%s；备份目录：%s\n' "$PHASE" "$BACKUP_DIR" >&2
    if [[ "$PHASE" == backup ]]; then
      printf '迁移尚未开始，尝试重新启动原有容器。\n' >&2
      "${COMPOSE[@]}" start api worker web || true
    elif [[ "$PHASE" == migrate ]]; then
      "${COMPOSE[@]}" stop web api worker || true
      printf '服务保持停止。请查看日志并按备份恢复文档处理；不要直接降级数据库。\n' >&2
    fi
    printf '源码可能已更新；请先恢复服务健康，再重试更新。备份仅在存在 COMPLETE 时有效。\n' >&2
  fi
}
trap on_exit EXIT
git merge --ff-only "$TARGET_COMMIT"
"${COMPOSE[@]}" config --quiet
printf '构建新版本（此阶段原服务继续运行）……\n'
printf 'XUCHUAN_UPDATE_PHASE=build\n'
"${COMPOSE[@]}" build

PHASE=backup
printf 'XUCHUAN_UPDATE_PHASE=backup\n'
printf '进入维护窗口，停止写入并备份数据库、原件及配置……\n'
"${COMPOSE[@]}" stop web api worker
"${COMPOSE[@]}" exec -T db pg_dump -U xuchuan -d xuchuan -Fc > "$BACKUP_DIR/database.dump"
"${COMPOSE[@]}" exec -T db pg_restore --list < "$BACKUP_DIR/database.dump" > /dev/null
# Docker can export the stopped container's actual mounted archive without
# creating another container from its old image (which may no longer exist).
# The trailing /. preserves the archive-root layout expected by restoration.
# pipefail is essential: gzip can succeed even when docker cp fails upstream.
docker cp "$API_CONTAINER:/data/archive/." - | gzip > "$BACKUP_DIR/archive.tar.gz.partial"
gzip -t "$BACKUP_DIR/archive.tar.gz.partial"
# docker cp emits the root directory entry even for an empty archive volume.
# Some tar versions accept a very short garbage stream as an empty archive;
# require an entry as well as a successful full read, without storing filenames.
tar -tzf "$BACKUP_DIR/archive.tar.gz.partial" | { IFS= read -r first_entry && [[ -n "$first_entry" ]] && cat > /dev/null; }
mv -- "$BACKUP_DIR/archive.tar.gz.partial" "$BACKUP_DIR/archive.tar.gz"
(
  cd -- "$BACKUP_DIR"
  CHECKSUM_FILES=(database.dump archive.tar.gz environment.env source.tar.gz
    source-commit.txt images.json alembic-current.txt)
  if [[ -f deployed-commit.txt ]]; then
    CHECKSUM_FILES+=(deployed-commit.txt)
  fi
  sha256sum "${CHECKSUM_FILES[@]}" > SHA256SUMS
  sha256sum --check --quiet SHA256SUMS
)
touch "$BACKUP_DIR/COMPLETE"

PHASE=migrate
printf 'XUCHUAN_UPDATE_PHASE=migrate\n'
# 显式执行迁移，避免复用上次已退出的迁移容器。
"${COMPOSE[@]}" run --rm --no-deps migrate
printf 'XUCHUAN_UPDATE_PHASE=restart\n'
bash ./一键部署.sh --no-build --skip-admin
printf '%s\n' "$TARGET_COMMIT" > runtime/deployment/commit
PHASE=complete
printf 'XUCHUAN_UPDATE_PHASE=complete\n'
printf '\n更新完成：%s\n备份：%s\n请将备份加密复制到另一台受控主机。\n' "$TARGET_COMMIT" "$BACKUP_DIR"
