"""Plan and execute supported Python tests inside the existing oracle sandbox."""
import ast

from .contract import Blocked


def catalog(path, text):
    """Collect exact plain-function and unittest names without importing user code."""
    def unsupported():
        raise Blocked('test_runtime_required', 'Unsupported or ambiguous test discovery in '+path)

    try:
        nodes=ast.parse(text).body
    except SyntaxError:
        unsupported()
    functions=[]
    classes={}
    for node in nodes:
        name=getattr(node,'name','')
        if name in ('load_tests','setup_function','teardown_function','setup_module','teardown_module'):
            unsupported()
        if isinstance(node,ast.ClassDef):
            methods=[m for m in node.body if getattr(m,'name','').startswith('test')]
            if not methods and not name.startswith('Test'):
                continue
            if (node.decorator_list or not methods or len(node.bases)!=1
                    or ast.unparse(node.bases[0]) not in ('TestCase','unittest.TestCase')
                    or name in classes or len({m.name for m in methods})!=len(methods)
                    or any(not isinstance(m,ast.FunctionDef) or any(isinstance(x,(ast.Yield,ast.YieldFrom))
                            for x in ast.walk(m)) for m in methods)):
                unsupported()
            classes[name]=sorted(m.name for m in methods)
        elif name.startswith('test_'):
            if (not isinstance(node,ast.FunctionDef) or node.decorator_list or node.args.args
                    or node.args.kwonlyargs or node.args.posonlyargs or node.args.vararg
                    or node.args.kwarg or name in functions or any(isinstance(n,(ast.Yield,ast.YieldFrom))
                                                                 for n in ast.walk(node))):
                unsupported()
            functions.append(name)
    return dict(functions=sorted(functions),classes=classes)


def script(path, expected, check_id, extra=None):
    """Run frozen names and reject empty discovery, skips, expected failures and errors."""
    names=sorted(expected['functions']+([extra] if extra else []))
    classes=expected['classes']
    return f"""
import importlib.util, sys, unittest
def run_suite():
    spec=importlib.util.spec_from_file_location('_cpc_test_' + {check_id!r}, {path!r})
    mod=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=mod
    try:
        spec.loader.exec_module(mod)
        names={names!r}
        classes={classes!r}
        if not names and not classes:
            raise RuntimeError('empty test selection')
        if sorted(k for k,v in vars(mod).items() if k.startswith('test_') and callable(v))!=names:
            raise RuntimeError('test discovery drift')
        suite=unittest.TestSuite()
        for cls,methods in classes.items():
            target=getattr(mod,cls)
            if not issubclass(target,unittest.TestCase) or unittest.defaultTestLoader.getTestCaseNames(target)!=methods:
                raise RuntimeError('unittest discovery drift')
            suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(target))
        result=unittest.TestResult()
        suite.run(result)
        if (result.errors or result.skipped or result.expectedFailures or result.unexpectedSuccesses
                or result.testsRun!=sum(map(len,classes.values()))):
            raise RuntimeError('unittest incomplete or fixture error')
        ok=result.wasSuccessful()
        for name in names:
            try:
                if getattr(mod,name)() is not None:
                    raise RuntimeError('unsupported test result')
            except AssertionError:
                ok=False
        return ok
    finally:
        sys.modules.pop(spec.name,None)
checks.append(dict(id={check_id!r},passed=run_suite()))
"""
