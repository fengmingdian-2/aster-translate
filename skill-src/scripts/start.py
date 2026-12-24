"""Interactive front-end. Secrets are entered without echo, never saved."""
import getpass
import os
from pathlib import Path
import sys
from job import config, digest, prepare
from provider import Provider
from paper import main


def run():
    root=Path(__file__).resolve().parents[1]
    value=sys.argv[1] if len(sys.argv)>1 and sys.argv[1] else input('请拖入 PDF 或粘贴文件路径：')
    src=Path(value.strip().strip('"\'')).resolve(strict=True)
    if src.suffix.lower()!='.pdf' or not src.is_file():raise ValueError('请指定一份 PDF。')
    cfgfile=root/'config.json'
    if not cfgfile.exists():cfgfile=root/'config.example.json'
    cfg=config(cfgfile);provider=Provider(cfg)
    work=src.parent/('.paper-zh-'+digest(src)[:12]);job=prepare(src,work)
    print('本地分析完成，未发送任何数据。工作目录：',work)
    print('共',job['pages'],'页；候选区域',len(job['regions']),'个，其中整页',sum(r['full_page'] for r in job['regions']),'个。')
    print('配置：',cfgfile)
    for name,(url,model,_) in [('文本',provider.text),('视觉',provider.vision)]:print(name,url.geturl(),model)
    print('可先打开工作目录检查截图。API 调用可能收费。')
    print('1 仅分析并退出（默认）\n2 仅发送待译文本及术语表\n3 发送待译文本、术语表和疑难截图（可能含整张扫描页）\n4 读取现有答案，本地重新排版')
    mode=input('确认你信任上方地址后选择：').strip()
    if mode not in ('2','3','4'):return 0
    args=[str(src),'--config',str(cfgfile),'--preview']
    if mode=='4':return main(['render',*args])
    names=[provider.text[2]]
    if mode=='3' and job['regions']:names.append(provider.vision[2])
    supplied=[]
    try:
        for name in dict.fromkeys(names):
            if not os.environ.get(name):
                if not sys.stdin.isatty():raise ValueError('请在本地交互终端输入密钥。')
                secret=getpass.getpass(f'请输入 {name}（不回显、不保存）：')
                if not secret:raise ValueError('未输入密钥，已取消。')
                os.environ[name]=secret;supplied.append(name)
        return main(['api',*args,'--send','regions' if mode=='3' else 'text'])
    finally:
        for name in supplied:os.environ.pop(name,None)

if __name__=='__main__':
    try:sys.exit(run())
    except KeyboardInterrupt:sys.exit('已取消。')
    except Exception as e:sys.exit('执行失败：'+str(e)[:500])
