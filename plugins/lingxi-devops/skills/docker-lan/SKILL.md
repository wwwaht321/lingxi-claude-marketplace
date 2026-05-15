---
name: docker-lan
description: Docker 局域网部署与管理技能。适用于：(1) 在局域网服务器上部署 Docker 应用和容器编排；(2) 管理远程服务器上的 Docker 容器（启停、日志、配置、更新）；(3) 创建 docker-compose.yml 编排多容器应用；(4) 排查 Docker 容器故障（启动失败、网络不通、性能问题）；(5) 用户提到"Docker""容器""compose""部署""容器化""docker-compose"等关键词；(6) 需要在 192.168.0.68/119/39 等服务器上操作 Docker 时。不适用于：非 Docker 的服务器维护（使用 server-maintenance）、浏览器自动化（使用 browser）、本地桌面虚拟化（使用 mano-cua）。
---

# Docker 局域网部署与管理

## 已知服务器 Docker 环境

| 服务器 | IP | SSH 端口 | 凭据 | Docker 用途 |
|--------|-----|----------|------|-------------|
| fnOS 服务器 | 192.168.0.68 | 22 | mgsnjtgzx / Njtg_6909 | farmOS 4.0.0 + PostgreSQL 17, compose 目录 ~/farmos |
| Ubuntu 物理 | 192.168.0.119 | 5522 | mgsnjtgzx / njtg_6909 | VirtualBox 宿主, 可部署 Docker |
| Ubuntu 服务器 | 192.168.0.39 | 22 | mgsnjtgzx / njtg_6909 | VirtualBox 宿主, 可部署 Docker |

## 远程 Docker 操作

通过 paramiko SSH 在远程服务器执行 Docker 命令。

### 连接模板

```python
import paramiko

def remote_docker(host, port, user, password, cmd, timeout=30):
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(host, port=port, username=user, password=password, timeout=10)
    stdin, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode()
    err = stderr.read().decode()
    ssh.close()
    return out, err

# 使用示例
out, err = remote_docker("192.168.0.68", 22, "mgsnjtgzx", "Njtg_6909", "docker ps -a")
```

或使用 sshpass（在 jupyter_cell_exec 中执行 shell 命令时）:

```bash
sshpass -p 'Njtg_6909' ssh -o StrictHostKeyChecking=no mgsnjtgzx@192.168.0.68 "docker ps -a"
```

### 辅助脚本

`scripts/docker_remote.py` 封装了常用 Docker 远程操作:

```bash
python scripts/docker_remote.py 192.168.0.68 ps          # 列出容器
python scripts/docker_remote.py 192.168.0.68 images      # 列出镜像
python scripts/docker_remote.py 192.168.0.68 logs farmos  # 查看日志
python scripts/docker_remote.py 192.168.0.68 stats       # 资源使用
python scripts/docker_remote.py 192.168.0.68 inspect farmos  # 容器配置
python scripts/docker_remote.py 192.168.0.68 system      # Docker 系统信息
python scripts/docker_remote.py 192.168.0.68 raw "docker system df"  # 任意命令
```

## 常见部署场景

### 1. 在远程服务器部署新服务

```python
# 步骤: 创建目录 -> 写入 docker-compose.yml -> 写入配置文件 -> docker compose up -d -> 验证

# 例: 在 192.168.0.68 上部署 Portainer
compose_yml = """
version: '3.8'
services:
  portainer:
    image: portainer/portainer-ce:latest
    restart: unless-stopped
    ports:
      - "9000:9000"
      - "9443:9443"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - portainer_data:/data
volumes:
  portainer_data: {}
"""

# 通过 SSH 写入文件并启动
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("192.168.0.68", 22, "mgsnjtgzx", "Njtg_6909", timeout=10)
sftp = ssh.open_sftp()

# 创建目录
try:
    sftp.mkdir("/home/mgsnjtgzx/portainer")
except:
    pass

# 写入 compose 文件
with sftp.file("/home/mgsnjtgzx/portainer/docker-compose.yml", "w") as f:
    f.write(compose_yml)

# 启动
stdin, stdout, stderr = ssh.exec_command("cd ~/portainer && docker compose up -d", timeout=120)
print(stdout.read().decode())
ssh.close()
```

### 2. 更新已有服务

```bash
# 拉取最新镜像 -> 重建并重启
sshpass -p 'Njtg_6909' ssh mgsnjtgzx@192.168.0.68 "cd ~/farmos && docker compose pull && docker compose up -d"
```

### 3. 查看和导出日志

```bash
# 实时日志 (最近 100 行 + 跟踪)
sshpass -p 'Njtg_6909' ssh mgsnjtgzx@192.168.0.68 "docker logs --tail 100 -f farmos"

# 导出日志到本地
sshpass -p 'Njtg_6909' ssh mgsnjtgzx@192.168.0.68 "docker logs farmos 2>&1" > farmos.log
```

## Docker Compose 编写指南

### 结构规范

- 必须设置 `restart: unless-stopped` 确保容器自动重启
- 敏感信息（密码）用 `${VAR}` 环境变量引用，不硬编码在 compose 文件中
- 持久化数据必须挂载到 named volumes 或 bind mounts
- 健康检查: 数据库服务建议加 `healthcheck`
- 网络隔离: 多服务场景用自定义网络

### 常用模式

```yaml
# 数据库 + 应用 标准模式
version: '3.8'
services:
  db:
    image: postgres:17-alpine
    restart: unless-stopped
    environment:
      POSTGRES_DB: mydb
      POSTGRES_USER: myuser
      POSTGRES_PASSWORD: ${DB_PASSWORD}
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U myuser"]
      interval: 10s
      timeout: 5s
      retries: 5

  app:
    image: myapp:latest
    restart: unless-stopped
    depends_on:
      db:
        condition: service_healthy
    ports:
      - "8080:80"
    environment:
      DB_HOST: db
      DB_PASSWORD: ${DB_PASSWORD}

volumes:
  pgdata: {}
```

### Compose 模板生成器

`scripts/compose_templates.py` 可快速生成常见场景的 compose 模板:

```bash
python scripts/compose_templates.py webapp    # Web 应用 (Nginx + 后端 + DB)
python scripts/compose_templates.py farm      # 农业管理系统
python scripts/compose_templates.py db        # 独立数据库 (PG + Redis)
python scripts/compose_templates.py monitor   # Portainer 监控
```

## 故障排查清单

| 现象 | 排查步骤 |
|------|----------|
| 容器启动后立即退出 | `docker logs <name>` 查看退出原因；检查环境变量、挂载路径、端口冲突 |
| 端口不通 | `docker port <name>` 确认映射；`netstat -tlnp` 检查主机端口占用 |
| 容器 OOM | `docker stats` 查看内存使用；调整 `mem_limit` 或增加 swap |
| 磁盘满 | `docker system df` 查看；`docker image prune -a` 清理无用镜像；`docker volume prune` 清理无用卷 |
| 网络不通 | `docker network ls` 查看网络；检查容器是否在同一网络；`docker exec <c> ping <c2>` 测试 |
| compose 启动失败 | `docker compose config` 验证语法；逐个 `docker compose up` 单独启动排查 |
| 镜像拉取失败 | 检查网络代理；考虑配置 Docker 镜像加速器（阿里云/中科大） |

## 镜像加速器配置

国内网络拉取 Docker Hub 镜像慢时，在服务器上配置:

```bash
# 创建 /etc/docker/daemon.json
sudo mkdir -p /etc/docker
sudo tee /etc/docker/daemon.json <<'EOF'
{
  "registry-mirrors": [
    "https://docker.1ms.run",
    "https://docker.xuanyuan.me"
  ]
}
EOF
sudo systemctl restart docker
```

## 安全注意事项

- 不要将数据库端口（5432/3306/6379）直接暴露到局域网外
- 生产环境密码通过 `.env` 文件或 Docker secrets 管理
- 定期 `docker image prune` 清理悬空镜像释放空间
- `docker compose down -v` 会删除卷数据，操作前须确认

## 启动流程

1. **先读取本 SKILL.md** — 获取服务器信息和操作模板
2. **读取 USER 记忆** — 确认最新服务器架构（IP/端口/凭据可能有变更）
3. 如涉及服务器巡检 → 联动 server-maintenance 技能

## 信息持久化

- 新部署的服务 → 写入 USER 记忆（IP、端口、用途、compose 目录路径）
- 服务配置变更 → 写入 USER 记忆
- 排查到的故障根因 → 写入 USER 记忆

## 检查点

- **docker compose down 之前**：必须向用户说明将停止的服务和影响
- **删除卷/数据之前**：必须明确告知数据将不可恢复
- **暴露端口到局域网之前**：确认端口安全性
- **修改防火墙规则之前**：说明影响范围
