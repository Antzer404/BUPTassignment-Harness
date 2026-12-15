"""HTTP 服务层：FastAPI 应用工厂（``create_app``）与路由。"""

from .app import UTF8JSONResponse, create_app

__all__ = ["create_app", "UTF8JSONResponse"]
