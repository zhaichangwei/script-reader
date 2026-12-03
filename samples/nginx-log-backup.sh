#!/bin/bash
# Nginx 日志备份脚本(运维常见场景)
LOG_DIR=/var/log/nginx
BACKUP_DIR=/backup/nginx
KEEP_DAYS=7

mkdir -p $BACKUP_DIR

# 压缩昨天的日志
if [ -d "$LOG_DIR" ]; then
    for f in $LOG_DIR/*.log; do
        gzip -c $f > $BACKUP_DIR/$(basename $f).$(date +%F).gz
    done
fi

# 清理过期备份
find $BACKUP_DIR -name "*.gz" -mtime +$KEEP_DAYS -delete

# 磁盘占用超过 80% 时告警
USAGE=$(df / | tail -1 | awk '{print $5}' | tr -d '%')
if [ "$USAGE" -gt 80 ]; then
    echo "磁盘占用 ${USAGE}%,请清理" | mail -s "磁盘告警" ops@example.com
fi
