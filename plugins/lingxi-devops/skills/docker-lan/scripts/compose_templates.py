#!/usr/bin/env python3
"""Docker Compose 模板生成器

根据常见服务需求快速生成 docker-compose.yml，支持自定义修改。

用法:
    python compose_templates.py <service_type> [options]

服务类型:
    webapp    - Web 应用 (nginx + Python/Node 后端 + PostgreSQL/MySQL)
    farm      - 农业管理系统 (farmOS 风格)
    api       - REST API 服务
    db        - 独立数据库 (PostgreSQL/MySQL/Redis)
    monitor   - 监控栈 (Portainer/Grafana)
    wordpress - WordPress 站点
    nextcloud - Nextcloud 私有云
    custom    - 从零开始
"""

import os
import sys
import yaml

TEMPLATES = {
    "webapp": {
        "description": "Web 应用标准模板 (Nginx 反向代理 + 后端 + 数据库)",
        "compose": {
            "version": "3.8",
            "services": {
                "app": {
                    "build": ".",
                    "restart": "unless-stopped",
                    "environment": {
                        "DB_HOST": "db",
                        "DB_PORT": "5432",
                        "DB_NAME": "myapp",
                        "DB_USER": "myuser",
                        "DB_PASS": "CHANGE_ME",
                        "APP_ENV": "production",
                    },
                    "volumes": ["./app:/app", "./data/app:/data"],
                    "depends_on": ["db"],
                    "ports": ["8000:8000"],
                },
                "db": {
                    "image": "postgres:16-alpine",
                    "restart": "unless-stopped",
                    "environment": {
                        "POSTGRES_DB": "myapp",
                        "POSTGRES_USER": "myuser",
                        "POSTGRES_PASSWORD": "CHANGE_ME",
                    },
                    "volumes": ["pgdata:/var/lib/postgresql/data"],
                },
                "nginx": {
                    "image": "nginx:alpine",
                    "restart": "unless-stopped",
                    "ports": ["80:80", "443:443"],
                    "volumes": ["./nginx.conf:/etc/nginx/nginx.conf:ro", "./app/public:/usr/share/nginx/html:ro"],
                    "depends_on": ["app"],
                },
            },
            "volumes": {"pgdata": {}},
        },
    },
    "farm": {
        "description": "农业管理系统模板 (类似 farmOS 架构)",
        "compose": {
            "version": "3.8",
            "services": {
                "farmos": {
                    "build": {
                        "context": ".",
                        "dockerfile": "Dockerfile",
                    },
                    "restart": "unless-stopped",
                    "ports": ["8080:80"],
                    "environment": {
                        "DB_HOST": "db",
                        "DB_PORT": "5432",
                        "DB_NAME": "farmos",
                        "DB_USER": "farmos",
                        "DB_PASS": "CHANGE_ME",
                    },
                    "volumes": ["./data/web:/var/www/html"],
                    "depends_on": ["db"],
                },
                "db": {
                    "image": "postgres:17-alpine",
                    "restart": "unless-stopped",
                    "environment": {
                        "POSTGRES_DB": "farmos",
                        "POSTGRES_USER": "farmos",
                        "POSTGRES_PASSWORD": "CHANGE_ME",
                    },
                    "volumes": ["pgdata:/var/lib/postgresql/data"],
                },
            },
            "volumes": {"pgdata": {}},
        },
    },
    "db": {
        "description": "独立数据库模板 (PostgreSQL + Redis)",
        "compose": {
            "version": "3.8",
            "services": {
                "postgres": {
                    "image": "postgres:17-alpine",
                    "restart": "unless-stopped",
                    "ports": ["5432:5432"],
                    "environment": {
                        "POSTGRES_DB": "mydb",
                        "POSTGRES_USER": "myuser",
                        "POSTGRES_PASSWORD": "CHANGE_ME",
                    },
                    "volumes": ["pgdata:/var/lib/postgresql/data"],
                },
                "redis": {
                    "image": "redis:7-alpine",
                    "restart": "unless-stopped",
                    "ports": ["6379:6379"],
                    "volumes": ["redisdata:/data"],
                    "command": "redis-server --appendonly yes",
                },
            },
            "volumes": {
                "pgdata": {},
                "redisdata": {},
            },
        },
    },
    "monitor": {
        "description": "Docker 监控管理模板 (Portainer)",
        "compose": {
            "version": "3.8",
            "services": {
                "portainer": {
                    "image": "portainer/portainer-ce:latest",
                    "restart": "unless-stopped",
                    "ports": ["9000:9000", "9443:9443"],
                    "volumes": ["/var/run/docker.sock:/var/run/docker.sock", "portainer_data:/data"],
                },
            },
            "volumes": {"portainer_data": {}},
        },
    },
}

def generate(template_name, output_dir="."):
    if template_name not in TEMPLATES:
        print(f"未知模板: {template_name}")
        print(f"可用模板: {', '.join(TEMPLATES.keys())}")
        return

    template = TEMPLATES[template_name]
    compose = template["compose"]

    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, "docker-compose.yml")

    with open(output_path, 'w') as f:
        yaml.dump(compose, f, default_flow_style=False, allow_unicode=True, sort_keys=False)

    print(f"✅ 已生成: {output_path}")
    print(f"模板说明: {template['description']}")
    print(f"⚠️ 请修改 docker-compose.yml 中的 CHANGE_ME 占位符!")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    generate(sys.argv[1])
