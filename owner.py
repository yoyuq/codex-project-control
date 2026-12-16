"""Run independently on a trusted owner terminal. Never supply private key paths to agents."""
from pathlib import Path
import argparse,getpass,json,os,sys
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

def create(path,password):
    if len(password)<12:raise ValueError('签名密钥口令至少 12 字节')
    key=Ed25519PrivateKey.generate()
    pem=key.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.PKCS8,ser.BestAvailableEncryption(password))
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f:f.write(pem)
    return key.public_key().public_bytes_raw().hex()

def sign(path,password,body):
    key=ser.load_pem_private_key(path.read_bytes(),password)
    if not isinstance(key,Ed25519PrivateKey) or key.public_key().public_bytes_raw().hex()!=body['owner']:
        raise ValueError('公钥与项目绑定不符')
    if body.get('domain')!='project-control/2.0-rc42':raise ValueError('签署域不符')
    data=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return key.sign(data).hex()

def main():
    p=argparse.ArgumentParser()
    p.add_argument('operation',choices=['create','sign'])
    p.add_argument('key',type=Path)
    p.add_argument('request',type=Path,nargs='?')
    args=p.parse_args()
    if not sys.stdin.isatty():raise ValueError('需要独立交互终端')
    if args.operation=='create':
        pw=getpass.getpass('输入新口令 ').encode()
        if getpass.getpass('再次输入 ').encode()!=pw:raise ValueError('口令不一致')
        print(create(args.key,pw));return
    if not args.request:raise ValueError('缺少确认请求')
    body=json.loads(args.request.read_text('utf-8-sig'))
    print(json.dumps(body,ensure_ascii=False,indent=2))
    action=body['action']
    if action=='approve' and body['plan'].get('integration')=='workspace':
        print('本次批准允许验收后将声明的文件写入工作区。')
    if action=='takeover':print('将撤销前任总控凭据，请独立核对新任身份和凭据指纹。')
    if input('核对项目、动作与计划后，输入 '+action+' 确认 ')!=action:raise ValueError('未签署')
    print(sign(args.key,getpass.getpass('签名口令 ').encode(),body))

if __name__=='__main__':
    try:main()
    except (KeyError,ValueError,TypeError,OSError) as exc:sys.exit(str(exc))

