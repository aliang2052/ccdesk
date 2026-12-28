#!/bin/zsh
# 把 dev（side 分支）放到线上，不重启后台。旧版留在 git 的 online 分支里：git show online~1:文件名
set -e
D=${0:A:h:h}; L=${D:h}; cd $D
[ -z "$(git status --porcelain -uno)" ] || { echo 先提交; exit 1; }
for f in $L/*.py $L/index.html $L/start.sh; do git show online:${f:t} 2>/dev/null | cmp -s - $f || { echo "线上有别人的改动 ${f:t}，先并进来"; exit 1; }; done
for f in *.py index.html start.sh; do cmp -s $f $L/$f || { cp $f $L/$f; echo "更新 $f"; }; done
git branch -f online side; curl -s localhost:47821/ping; echo; echo 上线完成，改了 .py 的话要重启后台才生效
