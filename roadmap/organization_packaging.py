"""Strict pinned packaging-root declarations; never run build metadata."""
import ast
import configparser
import re
import tomllib


def declared(path, data):
    text = data.decode('utf-8')
    if path == 'pyproject.toml':
        table = tomllib.loads(text).get('tool', {}).get('setuptools', {})
        return table.get('package-dir')
    if path == 'setup.cfg':
        config = configparser.ConfigParser(interpolation=None, strict=True)
        config.read_string(text)
        if 'package_dir' in config.defaults():
            raise ValueError('inherited package mapping')
        if not config.has_section('options') or 'package_dir' not in config['options']:
            return None
        value = config['options']['package_dir'].strip()
        if not (match := re.fullmatch(r'=\s*([a-zA-Z0-9_/]+|\.)', value)):
            raise ValueError('nonliteral or named package mapping')
        return {'': match[1]}
    tree = ast.parse(text, filename=path)
    imports = [a for s in tree.body if isinstance(s, ast.ImportFrom) and s.module == 'setuptools' and s.level == 0
               for a in s.names if a.name == 'setup']
    if len(imports) != 1:
        return None
    name = imports[0].asname or 'setup'
    calls = [s.value for s in tree.body if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
             and isinstance(s.value.func, ast.Name) and s.value.func.id == name]
    candidates = [k.value for node in calls for k in node.keywords if k.arg == 'package_dir']
    if not candidates:
        return None
    if len(calls) != 1 or len(candidates) != 1 or any(
        (isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, (ast.Store, ast.Del)))
        or (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == name)
        or (isinstance(n, ast.alias) and (n.asname or n.name.split('.')[0]) == name and n is not imports[0])
        for n in ast.walk(tree)
    ) or any(k.arg is None for k in calls[0].keywords):
        raise ValueError('ambiguous setup binding')
    node = candidates[0]
    if not isinstance(node, ast.Dict) or len(node.keys) != 1:
        raise ValueError('nonliteral or repeated package mapping')
    return ast.literal_eval(node)


def valid(value):
    if not isinstance(value, dict) or set(value) != {''} or not isinstance(value[''], str):
        raise ValueError('only a single unnamed root is supported')
    root = value['']
    if root in ('', '.'):
        return '.'
    if not re.fullmatch(r'[A-Za-z_]\w*(?:/[A-Za-z_]\w*)*', root, re.ASCII):
        raise ValueError('invalid package root')
    return root
