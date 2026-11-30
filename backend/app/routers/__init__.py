"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import handover, resource

# handover 固定前缀必须在通用 /api/{module} 之前注册，
# 否则 /api/handover/deliveries 会被资源路由当成模块 handover 的条目查询。
ROUTERS = [handover, resource]
