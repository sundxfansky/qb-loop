#!/usr/bin/env bash
set -euo pipefail
umask 077
docker compose version >/dev/null
base="$HOME/qb-loop"
mkdir -p -- "$base"
cd -- "$base"
if [[ ! -e compose.yaml ]]; then
  curl -fsSL https://raw.githubusercontent.com/sundxfansky/qb-loop/main/compose.yaml -o compose.yaml.tmp
  mv -- compose.yaml.tmp compose.yaml
fi
if [[ ! -e .env ]]; then
  password="$(openssl rand -hex 18)"
  printf 'ADMIN_PASSWORD=%s\n' "$password" > .env
  printf '首次登录密码为 %s\n' "$password"
fi
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
echo "设置保存在 $base/.env，请勿分享此文件。"
echo "默认仅监听服务器回环地址。在电脑上建立 SSH 隧道后访问 http://127.0.0.1:8787 。"
