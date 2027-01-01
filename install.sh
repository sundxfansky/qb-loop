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
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
echo "新安装请先在网页设置管理密码，再开放反向代理。升级时沿用原管理密码。"
echo "默认仅监听服务器回环地址。在电脑上建立 SSH 隧道后访问 http://127.0.0.1:8787 。"
