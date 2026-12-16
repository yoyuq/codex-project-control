"""Run independently on a trusted owner terminal. Never supply private key paths to agents."""
from pathlib import Path
import argparse,getpass,json,os,sys
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

def create(path,password):
    if len(password)<12:raise ValueError('Signing passphrase minimum 12 bytes')
    key=Ed25519PrivateKey.generate()
    pem=key.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.PKCS8,ser.BestAvailableEncryption(password))
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f:f.write(pem)
    return key.public_key().public_bytes_raw().hex()

def sign(path,password,body):
    key=ser.load_pem_private_key(path.read_bytes(),password)
    if not isinstance(key,Ed25519PrivateKey) or key.public_key().public_bytes_raw().hex()!=body['owner']:
        raise ValueError('Key does not match project')
    if body.get('domain')!='project-control/2.0-rc42':raise ValueError('Signing domain mismatch')
    data=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return key.sign(data).hex()

def main():
    p=argparse.ArgumentParser()
    p.add_argument('operation',choices=['create','sign'])
    p.add_argument('key',type=Path)
    p.add_argument('request',type=Path,nargs='?')
    args=p.parse_args()
    if not sys.stdin.isatty():raise ValueError('Separate interactive terminal required')
    if args.operation=='create':
        pw=getpass.getpass('New passphrase ').encode()
        if getpass.getpass('Repeat passphrase ').encode()!=pw:raise ValueError('Passphrases do not match')
        print(create(args.key,pw));return
    if not args.request:raise ValueError('Missing confirmation request')
    body=json.loads(args.request.read_text('utf-8-sig'))
    print(json.dumps(body,ensure_ascii=False,indent=2))
    action=body['action']
    if action=='approve' and body['plan'].get('integration')=='workspace':
        print('Approval permits writing the listed files after acceptance. ')
    if action=='takeover':print('The previous lead credentials will be revoked, Verify the new identity and credential fingerprint independently. ')
    if input('Check project, action and plan, Enter '+action+' to confirm ')!=action:raise ValueError('Not signed')
    print(sign(args.key,getpass.getpass('Signing passphrase ').encode(),body))

if __name__=='__main__':
    try:main()
    except (KeyError,ValueError,TypeError,OSError) as exc:sys.exit(str(exc))

