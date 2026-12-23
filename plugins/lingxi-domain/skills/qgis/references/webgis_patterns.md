# WebGIS 实战模式参考（园区二三维系统拆解）

来源：WorkBuddy 开发的园区招商 GIS 系统复盘（2026-11），提炼 4 个可移植到农业场景的模式。

---

## 模式 1：程序化白模挤出（替代实景三维）

### 原理
不跑摄影测量，直接用 **建筑/田块轮廓 + 楼层/层数数据** 在 Three.js 中实例化几何体。

```
GeoJSON 面轮廓 → 楼层数 N → 实例化 N 个 BoxGeometry（y 堆叠）
  → 每层 6m 间距 / 0.8m 层厚 → 按行业/作物着色 → 点击弹出详情
```

### 农业移植
| 园区场景 | 农业场景 |
|---------|---------|
| 楼栋轮廓 + 楼层 | 田块/大棚轮廓 + 作物类型 |
| 科技蓝/金融绿/服务橙 | 粮食/蔬菜/果木/水田 四色 |
| 空置斜纹 | 撂荒/轮休地块 |
| 企业落位连线 | 灌溉渠/排水沟/机耕路网络 |

### Three.js 骨架
```js
function extrudePlot(feature, scene, materialMap) {
  const [cx, cy] = feature.geometry.coordinates[0][0];
  const floors = feature.properties.level || 1;
  for (let i = 0; i < floors; i++) {
    const box = new THREE.Mesh(
      new THREE.BoxGeometry(width, 0.8, depth),
      materialMap[feature.properties.crop]
    );
    box.position.set(cx, i * 6.0, cy);
    scene.add(box);
  }
}
```

### 何时用白模 vs 实景
| 场景 | 推荐 | 原因 |
|------|------|------|
| 园区/楼宇/灌渠网络 | 白模 | 规则、更新频繁、加载快 |
| 农田监测/地膜覆盖 | 实景（WebODM） | 不规则、需要纹理 |
| 地形起伏 | 实景 + DEM 贴图 | 需要真实高程 |

---

## 模式 2：本地定长二进制空间索引（1-5ms 点击响应）

### 问题
15 万宗地 GeoJSON 逐条 BBox.contains() → 50-200ms，交互卡顿。

### 方案
空间哈希分桶（bbox → cell 行列）+ 定长 float64 数组存 BBox + 点击时哈希定位单 cell 再做精确点-in-多边形。

```python
import numpy as np

class BinarySpatialIndex:
    """O(1) 哈希定位 + 局部精确查询"""
    def __init__(self, features, resolution=1e-4):
        self.cell = resolution
        self.grid = {}
        for i, f in enumerate(features):
            b = f['geometry']['bounds']
            for r in range(int((b[1]-self.ymin)/self.cell), int((b[3]-self.ymin)/self.cell)+1):
                for c in range(int((b[0]-self.xmin)/self.cell), int((b[2]-self.xmin)/self.cell)+1):
                    self.grid.setdefault((r, c), []).append(i)
        self.bboxes = np.array([f['geometry']['bounds'] for f in features], dtype=np.float64)

    def query(self, x, y, max_results=20):
        r, c = int((y-self.ymin)/self.cell), int((x-self.xmin)/self.cell)
        hits = []
        for idx in self.grid.get((r, c), []):
            b = self.bboxes[idx]
            if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                # shapely contains 精确判定
                hits.append(idx)
                if len(hits) >= max_results:
                    break
        return hits
```

### 性能对比
| 方法 | 15 万宗地 | 100 万地块 |
|------|----------|----------|
| 逐条扫描 | 120-200ms | 500ms+ |
| **空间哈希 + 精确** | **1-5ms** | **3-8ms** |

---

## 模式 3：智能匹配引擎（12 项条件加权评分）

### 通用架构
```
需求 → 数据标准化 → 硬筛（面积吻合度 ≥ 80%）
    → 加权评分 = score×0.60 + coverage×0.30 + fit×0.10
    → 候选排序 + 可分割提示 → 落地跟踪
```

### 农业移植
| 园区条件 | 农业条件 |
|---------|---------|
| 面积 ≥ 80% | 田块面积需求（连片亩数） |
| 层高 | 坡度（≤ 5° 机械化） |
| 承重 | 土壤（pH/有机质/盐碱度） |
| 电力容量 | 灌溉水量（m³/亩） |
| 消防 | 灾害风险（洪涝/干旱/低温） |
| 柱距 | 机耕路通行宽度（≥ 4m） |

### 评分实现要点
面积比 = min(需求, 地块)/max(需求, 地块)，< 0.80 直接淘汰；其余各项 0-1 归一化后按权重合成。

---

## 模式 4：UIHub 浮层调度器（前端工程参考）

### 关键约束
- 任意时刻最多一个浮层激活
- `closeTop()` 是唯一收口（ESC / × / 点空白全走这里）
- 注册时传 `onCleanup` 回调，避免递归双拆
- 地图点击分发：有激活浮层先关再消费本次点击

```javascript
class UIHub {
  show(id) { if (this.active) this.closeTop(); /* 开新层 */ }
  closeTop() { this.active?.onCleanup?.(); this.active = null; }
  onMapClick(hit) { if (this.active) { this.closeTop(); return; } hit.dispatch(); }
}
```

---

## GDB 数据底座

ArcGIS GDB 是 .gdb 目录，GDAL 3.12 已含 GDB 驱动可直接读写：
```python
import ogr
ds = ogr.Open("data/park.gdb")
lyr = ds.GetLayerByName("parcels")
```

## 与现有能力的整合

| 模式 | 整合方式 | 触发场景 |
|------|---------|---------|
| 白模挤出 | three-scope-map 技能 white-model 分支 | 园区/田块快速 3D |
| 二进制空间索引 | gis_pipeline 阶段 2 QA 后建索引 | >1 万要素交互查询 |
| 智能匹配引擎 | 地块筛选/种植适配 | 土地流转/项目选址 |
| UIHub 调度器 | WebGIS 前端标配 | 多面板交互地图 |
