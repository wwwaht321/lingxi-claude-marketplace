#!/usr/bin/env python3
"""Docker 局域网远程管理辅助脚本（paramiko 版本）

用法:
    python docker_remote.py <host> <command> [args...]

示例:
    python docker_remote.py 192.168.0.68 ps
    python docker_remote.py 192.168.0.68 logs farmos
    python docker_remote.py 192.168.0.68 images
    python docker_remote.py 192.168.0.68 stats
    python docker_remote.py 192.168.0.68 inspect farmos
    python docker_remote.py 192.168.0.68 system
    python docker_remote.py 192.168.0.68 exec farmos "ls /app"
    python docker_remote.py 192.168.0.68 raw "docker system prune -f"
"""

import paramiko
import json
import sys
import os

SERVERS = {
    "192.168.0.68": {"user": "mgsnjtgzx", "pass": "Njtg_6909", "port": 22, "name": "fnOS (Docker)"},
    "192.168.0.119": {"user": "mgsnjtgzx", "pass": "njtg_6909", "port": 5522, "name": "Ubuntu 物理"},
    "192.168.0.39": {"user": "mgsnjtgzx", "pass": "njtg_6909", "port": 22, "name": "Ubuntu 服务器"},
}

SSH_TIMEOUT = 30

def get_server(host):
    if host in SERVERS:
        return SERVERS[host]
    return {"user": "mgsnjtgzx", "pass": "njtg_6909", "port": 22, "name": host}

def run_remote(host, cmd, timeout=SSH_TIMEOUT):
    srv = get_server(host)
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(host, port=srv["port"], username=srv["user"],
                password=srv["pass"], timeout=10)
    stdin, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode()
    err = stderr.read().decode()
    code = stdout.channel.recv_exit_status()
    ssh.close()
    return out, err, code

def cmd_ps(host):
    fmt = "table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}\t{{.Size}}"
    out, err, code = run_remote(host, f"docker ps -a --format \'{fmt}\'")
    print(f"=== {host} ({get_server(host)['name']}) ===")
    print(out if out.strip() else "无容器")
    return out

def cmd_images(host):
    fmt = "table {{.Repository}}\t{{.Tag}}\t{{.Size}}\t{{.CreatedSince}}"
    out, err, code = run_remote(host, f"docker images --format \'{fmt}\'")
    print(f"=== {host} 镜像 ===")
    print(out if out.strip() else "无镜像")
    return out

def cmd_logs(host, container, tail=50):
    out, err, code = run_remote(host, f"docker logs --tail {tail} {container}", timeout=15)
    print(f"=== {container} 最近 {tail} 行日志 ===")
    print(out)
    return out

def cmd_stats(host):
    fmt = "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.NetIO}}\t{{.BlockIO}}"
    out, err, code = run_remote(host, f"docker stats --no-stream --format \'{fmt}\'", timeout=20)
    print(f"=== {host} 资源使用 ===")
    print(out if out.strip() else "无运行中容器")
    return out

def cmd_inspect(host, container):
    out, err, code = run_remote(host, f"docker inspect {container}", timeout=15)
    if code != 0:
        print(f"容器 {container} 不存在: {err}")
        return None
    try:
        info = json.loads(out)
        if info:
            c = info[0]
            print(f"=== {container} 配置 ===")
            print(f"镜像: {c['Config'].get('Image', '?')}")
            print(f"状态: {c['State'].get('Status', '?')}")
            print(f"创建: {c['Created']}")
            print(f"重启策略: {c['HostConfig'].get('RestartPolicy', {})}")
            ports = c['NetworkSettings'].get('Ports', {})
            if ports:
                print("端口映射:")
                for k, v in ports.items():
                    if v:
                        for binding in v:
                            hp = binding.get('HostPort', '?')
                            print(f"  {hp} -> {k}")
            env = c['Config'].get('Env', [])
            if env:
                print(f"环境变量 ({len(env)} 个):")
                for e in env:
                    if any(kw in e.upper() for kw in ['PASS', 'SECRET', 'TOKEN', 'KEY']):
                        print(f"  {e.split('=')[0]}=***")
                    else:
                        print(f"  {e}")
            volumes = c.get('Mounts', [])
            if volumes:
                print("挂载卷:")
                for vol in volumes:
                    print(f"  {vol.get('Source','?')} -> {vol.get('Destination','?')} ({vol.get('Type','?')})")
            return c
    except json.JSONDecodeError:
        print(f"解析失败: {out[:200]}")
        return None

def cmd_system(host):
    out, err, code = run_remote(
        host,
        "docker info --format \'{{.ServerVersion}}|{{.OperatingSystem}}|{{.NCPU}}|{{.MemTotal}}\'",
        timeout=15
    )
    print(f"=== {host} Docker 系统信息 ===")
    if out and '|' in out:
        parts = out.strip().split('|')
        labels = ["Docker 版本", "操作系统", "CPU 数", "总内存"]
        for label, val in zip(labels, parts):
            if '内存' in label:
                try:
                    mb = int(val) / (1024*1024)
                    val = f"{mb:.1f} GB"
                except:
                    pass
            print(f"  {label}: {val}")
    else:
        print(out)
    out2, _, _ = run_remote(host, "docker system df", timeout=15)
    if out2:
        print(out2)
    return out

def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    host = sys.argv[1]
    command = sys.argv[2]
    args = sys.argv[3:]

    if command == "ps":
        cmd_ps(host)
    elif command == "images":
        cmd_images(host)
    elif command == "logs":
        container = args[0] if args else ""
        tail = int(args[1]) if len(args) > 1 else 50
        if container:
            cmd_logs(host, container, tail)
        else:
            print("用法: docker_remote.py <host> logs <container> [tail_lines]")
    elif command == "stats":
        cmd_stats(host)
    elif command == "inspect":
        container = args[0] if args else ""
        if container:
            cmd_inspect(host, container)
        else:
            print("用法: docker_remote.py <host> inspect <container>")
    elif command == "system":
        cmd_system(host)
    elif command == "exec":
        if not args:
            print("用法: docker_remote.py <host> exec <container> <shell_cmd>")
            sys.exit(1)
        container = args[0]
        shell_cmd = " ".join(args[1:])
        out, err, code = run_remote(host, f"docker exec {container} {shell_cmd}", timeout=30)
        print(out)
        if err:
            print(f"STDERR: {err}")
    elif command == "compose":
        compose_cmd = " ".join(args)
        out, err, code = run_remote(host, f"cd ~/farmos && {compose_cmd}", timeout=60)
        print(out)
        if err:
            print(f"STDERR: {err}")
    elif command == "raw":
        raw_cmd = " ".join(args)
        out, err, code = run_remote(host, raw_cmd, timeout=60)
        print(out)
        if err:
            print(f"STDERR: {err}")
    else:
        docker_cmd = f"docker {command} {' '.join(args)}"
        out, err, code = run_remote(host, docker_cmd, timeout=30)
        print(out)
        if err and code != 0:
            print(f"STDERR: {err}")

if __name__ == "__main__":
    main()
