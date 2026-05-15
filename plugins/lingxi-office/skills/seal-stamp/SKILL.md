---
name: seal-stamp
description: 生成中国篆刻风格的印章印模图片。当用户要求制作印章、生成印模、篆刻效果、做章、盖印、刻章、印章图片、个人印章、姓名章、闲章、公章、方印、圆印、电子印章、九叠篆、朱文印、白文印，或需要将姓名/文字转化为中国传统印章样式时使用。支持方形/圆形/椭圆公章、朱文(阳刻)/白文(阴刻)、多种文字排列、金石岁月效果、宣纸背景叠加。输出透明背景 PNG 或带宣纸背景的完整效果。
---

# 篆刻印模生成器

生成中国篆刻风格的印章图片，模拟真实的篆刻美学效果。

## 核心脚本

**`scripts/generate_seal.py`** — 单个印章生成，支持全部参数。

**`scripts/batch_generate.py`** — 批量生成，从文本列表或文件批量产出印章。

## 快速使用

```bash
python scripts/generate_seal.py --text "王五之印" -o seal.png
python scripts/generate_seal.py --text "张三" --shape circle --style baiwen -o seal.png
python scripts/generate_seal.py --text "某某有限公司" --shape ellipse -o seal.png
```

## 参数说明

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `--text, -t` | 印章文字（必需） | — |
| `--output, -o` | 输出路径 | seal.png |
| `--shape, -s` | 形状: square / circle / ellipse | square |
| `--style` | 刻法: zhuwen(朱文/阳刻) / baiwen(白文/阴刻) | zhuwen |
| `--columns, -c` | 列数(0=自动)，仅方形 | 0(自动) |
| `--size` | 像素尺寸 | 400 |
| `--font, -f` | 字体路径(TTF/OTF) | 自动查找 |
| `--aging` | 磨损效果强度 0~1 | 0.3 |
| `--border-width` | 边框粗细(px) | 8 |
| `--padding-ratio` | 文字区内边距比例 | 0.08 |
| `--paper` | 叠加宣纸纹理背景 | false |

## 篆刻知识

### 印章类型

- **姓名章**：刻姓名，常用于书画落款。2~4字，方形，多为白文
- **闲章**：刻成语/吉语（如"大吉祥""长乐""舍得"），方形或椭圆形，朱文白文均可
- **公章/官印**：单位名称，圆形或椭圆形，朱文为主
- **藏书章**：刻"XX藏书""XX读过"等，方形为主

### 朱文 vs 白文

- **朱文（阳刻）**：笔画凸起，盖印后文字为红色。效果：文字红色，背景透明
- **白文（阴刻）**：笔画凹入，盖印后文字为白色（纸色）。效果：整个印面红色，文字处透明

### 文字排列规则（方形印）

篆刻传统为**右起竖读**。脚本自动处理：

- 1~2字 → 1列竖排
- 3~6字 → 2列（右列先读）
- 7~9字 → 3列

用 `--columns` 可手动指定。

### 字体建议

篆刻首选篆书/宋体/仿宋，笔画均匀方正。将 TTF 字体放入 `assets/` 目录即可自动加载。

推荐寻找的字体类型（需自行下载放入 assets/）：
- 篆书体（最佳效果）
- 峄山碑篆体（免费商用）
- 方正小篆体
- 宋体/仿宋（系统自带，可作备选）

## 高级用法

### 宣纸背景

`--paper` 参数会在印章周围生成仿宣纸纹理背景：

```bash
python scripts/generate_seal.py --text "王五" --paper --paper-size 600 -o seal_on_paper.png
```

### 批量生成

```bash
python scripts/batch_generate.py --names "张三" "李四" "王五" -o ./seals/ --shape circle
python scripts/batch_generate.py --input names.txt -o ./seals/ --style baiwen --paper
```

names.txt 格式（每行一个，支持 Tab 分隔）：
```
张三之印
李四    李四白文
王五    五之印章
```

### 极简/无磨损效果

```bash
python scripts/generate_seal.py --text "清" --aging 0 -o clean_seal.png
```

### 大尺寸高清

```bash
python scripts/generate_seal.py --text "大吉" --size 1200 --aging 0.1 -o hd_seal.png
```

## 实现说明

- 输出为透明背景 RGBA PNG，可叠加到任意背景
- 岁月效果包含：随机去点（石质磨损）、高斯模糊、裂纹线
- 椭圆公章自动添加中心五角星
- 圆形印文字沿弧线环绕排列
- 脚本通过 python_cell_exec 调用，传入实际字体路径和输出路径
