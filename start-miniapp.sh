#!/usr/bin/env bash
# One terminal: temporary HTTPS + Django + Telegram bot. No domain/account needed.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -x venv/bin/python ]]; then
  echo 'Не найден venv/bin/python. Сначала создайте окружение по README.' >&2
  exit 1
fi
# SSH is the default alternative for phones that cannot reach trycloudflare.com.
miniapp_provider=localhost-run
miniapp_args=("$@")
for ((miniapp_index=0; miniapp_index<${#miniapp_args[@]}; miniapp_index++)); do
  case "${miniapp_args[$miniapp_index]}" in
    --provider=*) miniapp_provider="${miniapp_args[$miniapp_index]#--provider=}" ;;
    --provider) miniapp_provider="${miniapp_args[$((miniapp_index+1))]:-}" ;;
  esac
done
if [[ "$miniapp_provider" == localhost-run ]]; then
  if ! command -v ssh >/dev/null; then
    echo 'SSH не найден. Запустите bash start-miniapp.sh --provider cloudflare' >&2
    exit 1
  fi
  exec venv/bin/python manage.py runminiapp --provider localhost-run "$@"
fi
if [[ "$miniapp_provider" != cloudflare ]]; then
  echo 'Допустимые провайдеры: localhost-run, cloudflare' >&2
  exit 1
fi
miniapp_cloudflared="$(command -v cloudflared || true)"
if [[ -z "$miniapp_cloudflared" ]]; then
  miniapp_cloudflared="$PWD/.tools/cloudflared"
  if [[ ! -x "$miniapp_cloudflared" ]]; then
    case "$(uname -m)" in
      x86_64) miniapp_arch=amd64 ;;
      aarch64|arm64) miniapp_arch=arm64 ;;
      *) echo 'Установите cloudflared для своей архитектуры и повторите запуск.' >&2; exit 1 ;;
    esac
    mkdir -p .tools
    miniapp_download="$(mktemp "$PWD/.tools/cloudflared-download.XXXXXX")"
    trap 'rm -f -- "$miniapp_download"' EXIT
    echo 'Скачиваю cloudflared в папку проекта…'
    if ! curl --fail --location --proto '=https' --tlsv1.2 --connect-timeout 10 --max-time 180 \
      "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${miniapp_arch}" \
      --output "$miniapp_download"; then
      echo 'Не удалось скачать cloudflared. Проверьте интернет и доступ к github.com, затем повторите запуск.' >&2
      exit 1
    fi
    chmod 755 "$miniapp_download"
    mv -- "$miniapp_download" "$miniapp_cloudflared"
    trap - EXIT
  fi
fi
exec venv/bin/python manage.py runminiapp --provider cloudflare --cloudflared "$miniapp_cloudflared" "$@"
