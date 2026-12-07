import gc
import vfs
from flashbdev import bdev

try:
    if bdev:
        vfs.mount(bdev, "/")
except OSError:
    import inisetup

    inisetup.setup()

import os
from os import mkdir,rename,rmdir
import dev
import shell

def ls(path=None):
    ret=None
    if path:
        ret=os.listdir(path)
    else:
        ret=os.listdir()
    if path:
        if path[-1]!=os.sep:
            path+=os.sep
    for e in ret:
        if os.stat(path+e if path else e)[0]&0x4000:
            print("d "+e)
        else:
            print("  "+e)


def cd(path):
    os.chdir(path)

def cwd():
    print(os.getcwd())

def rm(path):
    os.remove(path)

def run(path):
    with open(path,"r") as f:
        exec(f.read())

def edit(path=None):
    shell._OpenEditor(path)

def batt():
    print(str(dev.batt_uv())+"V")

try:
    dev._Init()
except Exception as e:
    # 初始化失败不能黑屏死机：把错误打到串口，尽量继续启动
    import sys
    sys.print_exception(e)

try:
    shell._Init()
except Exception as e:
    import sys
    sys.print_exception(e)

# 开机阶段【绝不做】任何内存清空/重置判定：冻结模块加载后水位本来就偏高，
# 在这里触发 wipe 会造成「启动 -> 清空 -> 软复位 -> 启动」无限循环
# （屏幕来不及亮 = 黑屏，USB 串口反复重枚举 = 读不到任何数据）。
# 需要清空内存时由用户在命令面板里显式执行 dev.wipe()，一次上电只执行一次。
