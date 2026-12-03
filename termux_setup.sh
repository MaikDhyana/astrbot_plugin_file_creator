#!/data/data/com.termux/files/usr/bin/bash
# AstrBot 视频编码桥接 —— Termux 端一键准备脚本
# 用法：bash /sdcard/Download/termux_setup.sh

echo "===================================="
echo " Termux 环境自检"
echo "===================================="
echo "设备架构: $(uname -m)"
echo ""

echo "[1/4] 检查 ffmpeg"
if command -v ffmpeg >/dev/null 2>&1; then
  echo "  ✓ 已安装: $(command -v ffmpeg)"
  ffmpeg -version 2>/dev/null | head -1 | sed 's/^/    /'
else
  echo "  ✗ 没装，正在安装（可能要几分钟）..."
  pkg install -y ffmpeg
  if command -v ffmpeg >/dev/null 2>&1; then
    echo "  ✓ 安装完成: $(command -v ffmpeg)"
  else
    echo "  ✗ 安装失败，请检查网络后重试"
    exit 1
  fi
fi
echo ""

echo "[2/4] 检查 python"
if command -v python >/dev/null 2>&1; then
  echo "  ✓ 已安装: $(command -v python) $(python --version 2>&1)"
else
  echo "  ✗ 没装，正在安装..."
  pkg install -y python
  if command -v python >/dev/null 2>&1; then
    echo "  ✓ 安装完成"
  else
    echo "  ✗ 安装失败"
    exit 1
  fi
fi
echo ""

echo "[3/4] 检查桥接脚本"
if [ -f "$HOME/termux_ffmpeg_server.py" ]; then
  echo "  ✓ 已存在: $HOME/termux_ffmpeg_server.py"
else
  if [ -f /sdcard/Download/termux_ffmpeg_server.py ]; then
    cp /sdcard/Download/termux_ffmpeg_server.py "$HOME/"
    echo "  ✓ 已从下载目录复制"
  else
    echo "  ✗ 找不到 termux_ffmpeg_server.py"
    echo "    请确认它已经下载到 /sdcard/Download/"
    exit 1
  fi
fi
echo ""

echo "[4/4] 启动编码服务"
if command -v curl >/dev/null 2>&1 && curl -s -m 2 http://127.0.0.1:8765/health >/dev/null 2>&1; then
  echo "  ✓ 服务已经在运行了"
else
  # 先杀掉可能残留的旧进程
  pkill -f termux_ffmpeg_server.py 2>/dev/null
  sleep 1
  nohup python "$HOME/termux_ffmpeg_server.py" > "$HOME/ffmpeg_bridge.log" 2>&1 &
  echo "  启动中..."
  sleep 3
fi

echo ""
echo "===================================="
echo " 验证结果"
echo "===================================="
if command -v curl >/dev/null 2>&1; then
  RESULT=$(curl -s -m 3 http://127.0.0.1:8765/health)
  if [ -n "$RESULT" ]; then
    echo "  ✓ 服务正常"
    echo "    $RESULT"
  else
    echo "  ✗ 服务没响应，看看日志："
    tail -20 "$HOME/ffmpeg_bridge.log" 2>/dev/null
    exit 1
  fi
else
  echo "  （没有 curl，请手动访问 http://127.0.0.1:8765/health 验证）"
fi

echo ""
echo "全部就绪。接下来："
echo "  1. 装 AstrBot 插件"
echo "  2. 插件配置里「Termux 编码服务」填 http://127.0.0.1:8765"
echo "  3. 让 AI 做个视频试试"
echo ""
echo "服务日志: ~/ffmpeg_bridge.log"
echo "想停止服务: pkill -f termux_ffmpeg_server.py"
