"""共享的 pytest 配置:在导入 src 之前固定 JWT_SECRET。

本地开发环境可能缺少 psycopg-pool(它只随完整依赖安装)。缺少时补一个最小
桩模块,使不触达数据库的测试可以收集运行;需要真实数据库的测试仍由
DATABASE_URL 控制跳过。生产镜像按 requirements.txt 安装,不会用到此桩。
"""
import os
import sys
import types

os.environ.setdefault("JWT_SECRET", "integration-test-secret-integration-test-secret-00")

try:
    import psycopg_pool  # noqa: F401
except ModuleNotFoundError:
    stub = types.ModuleType("psycopg_pool")

    class PoolTimeout(Exception):
        pass

    class ConnectionPool:
        def __init__(self, *args, **kwargs):
            self.args = args

        def open(self, *args, **kwargs):
            return None

        def close(self):
            return None

        def connection(self, *args, **kwargs):
            raise RuntimeError("psycopg-pool is not installed in this environment.")

    stub.PoolTimeout = PoolTimeout
    stub.ConnectionPool = ConnectionPool
    sys.modules["psycopg_pool"] = stub
