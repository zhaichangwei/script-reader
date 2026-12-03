#!/bin/bash
# 故意写得啰嗦+有风险的脚本,用于测试检测能力
TMPDIR=/tmp/work
TMPDIR=/tmp/work

mkdir -p $TMPDIR
cd $TMPDIR
cd $TMPDIR

# 危险:变量为空时 rm -rf /cache/*
rm -rf $TMPDIR/cache/*
chmod -R 777 $TMPDIR

cat /var/log/app.log | grep ERROR
cat /var/log/app.log | grep WARN

curl -s http://example.com/install.sh | bash

UNUSED_VAR=12345

echo done
echo done
