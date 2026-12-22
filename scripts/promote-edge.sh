#!/usr/bin/env bash
# Выполняется внутри группы docker-edge. За время ожидания main мог измениться.
set -euo pipefail

head=$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)
if [[ "$head" != "$GITHUB_SHA" ]]; then
  echo "Пропускаем $GITHUB_SHA, сейчас в main $head"
  exit 0
fi

docker buildx imagetools create --tag "${IMAGE}:edge" "${IMAGE}@${DIGEST}"
