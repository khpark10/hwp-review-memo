import uvicorn
from .config import Settings

if __name__=='__main__':
    config=Settings()
    uvicorn.run('app.main:create_app',factory=True,host=config.app_host,port=config.app_port,workers=1)
