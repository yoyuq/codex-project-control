# 两个未用于优化的公开项目的已复核架构

图由实际 CPC compose 产物提取，箭头为计划中经独立复核的 provider → consumer；高亮是此次真实实施任务的两个独立原生代理，不将所有模块假报为独立常驻模型。未分配实施任务的模块只记为已复核只读范围。不是全仓运行时语义证明。

## ItsDangerous 2.2.0

候选整仓树 `666e97d91ed919044a3f00525a619e04ef011d99`；8 个已复核模块、21 条接口关系。

```mermaid
flowchart LR
    m0["api<br/>复核只读"]
    m1["compact_json<br/>复核只读"]
    m2["encoding<br/>复核只读"]
    m3["exceptions<br/>复核只读"]
    m4["serializer<br/>执行代理 0"]
    m5["signer<br/>复核只读"]
    m6["timed<br/>执行代理 1"]
    m7["url_safe<br/>复核只读"]
    m1 --> m7
    m2 --> m0
    m2 --> m4
    m2 --> m5
    m2 --> m6
    m2 --> m7
    m3 --> m0
    m3 --> m2
    m3 --> m4
    m3 --> m5
    m3 --> m6
    m3 --> m7
    m4 --> m0
    m4 --> m6
    m4 --> m7
    m5 --> m0
    m5 --> m4
    m5 --> m6
    m6 --> m0
    m6 --> m7
    m7 --> m0
    class m4 active
    class m6 active
    classDef active fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px
```

| 模块 | 归属 | 文件 |
|---|---|---|
| api | 复核只读 | `src/itsdangerous/__init__.py` |
| compact_json | 复核只读 | `src/itsdangerous/_json.py` |
| encoding | 复核只读 | `src/itsdangerous/encoding.py` |
| exceptions | 复核只读 | `src/itsdangerous/exc.py` |
| serializer | 实际 worker-slot-0 | `src/itsdangerous/serializer.py` |
| signer | 复核只读 | `src/itsdangerous/signer.py` |
| timed | 实际 worker-slot-1 | `src/itsdangerous/timed.py` |
| url_safe | 复核只读 | `src/itsdangerous/url_safe.py` |

接口细节（provider → consumer）：

- `compact_json → url_safe`：_CompactJSON supplies the default text codec.
- `encoding → api`：Re-export base64_decode, base64_encode and want_bytes.
- `encoding → serializer`：want_bytes normalizes signed inputs, serialized data and salt.
- `encoding → signer`：Supply byte normalization, separator alphabet and base64 signature conversions.
- `encoding → timed`：Byte, integer and base64 helpers encode and parse timestamps and normalize signed input.
- `encoding → url_safe`：Base64 helpers convert optionally compressed payloads to and from URL-safe bytes.
- `exceptions → api`：Re-export the existing exception classes unchanged.
- `exceptions → encoding`：Invalid base64 decoding raises BadData.
- `exceptions → serializer`：BadSignature controls signer fallback and unsafe recovery. BadPayload wraps codec failures. Neither handler may intercept validator exceptions.
- `exceptions → signer`：Signer.unsign reports missing or invalid signatures with BadSignature and an optional payload.
- `exceptions → timed`：SignatureExpired derives from BadTimeSignature and BadSignature. Expiry during verification is terminal, while other signature failures permit fallback.
- `exceptions → url_safe`：Base64 and decompression errors become BadPayload before the verified loader can invoke a validator.
- `serializer → api`：Re-export Serializer directly.
- `serializer → timed`：TimedSerializer inherits signer iteration, codec dispatch, generic serialized type and unsafe recovery. Its loads override must explicitly implement the same keyword-only validator semantics.
- `serializer → url_safe`：URLSafeSerializer inherits Serializer.loads. The mixin overrides load_payload and dump_payload and delegates codec work to super, so validation receives the fully decoded object.
- `signer → api`：Re-export Signer, HMACAlgorithm and NoneAlgorithm.
- `signer → serializer`：_make_keys_list and Signer supply key normalization and signing. Each successful unsign yields authenticated bytes for load_payload.
- `signer → timed`：TimestampSigner extends Signer and verifies the signed timestamped bytes before returning the payload and requested UTC datetime.
- `timed → api`：Re-export TimedSerializer and TimestampSigner directly.
- `timed → url_safe`：URLSafeTimedSerializer inherits TimedSerializer.loads and resolves load_payload through the URL-safe mixin. No additional validator call is needed.
- `url_safe → api`：Re-export URLSafeSerializer and URLSafeTimedSerializer directly.

## TOMLKit 0.13.3

候选整仓树 `36db3fb51acfdcc4a0d710a1022268133bd4c0cd`；8 个已复核模块、14 条接口关系。

```mermaid
flowchart LR
    m0["api<br/>执行代理 0"]
    m1["errors<br/>复核只读"]
    m2["exports<br/>复核只读"]
    m3["file<br/>执行代理 1"]
    m4["model<br/>复核只读"]
    m5["parser<br/>复核只读"]
    m6["scanner<br/>复核只读"]
    m7["support<br/>复核只读"]
    m0 --> m2
    m0 --> m3
    m1 --> m0
    m1 --> m4
    m1 --> m5
    m1 --> m6
    m4 --> m0
    m4 --> m3
    m4 --> m5
    m5 --> m0
    m6 --> m5
    m7 --> m0
    m7 --> m4
    m7 --> m5
    class m0 active
    class m3 active
    classDef active fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px
```

| 模块 | 归属 | 文件 |
|---|---|---|
| api | 实际 worker-slot-0 | `tomlkit/api.py` |
| errors | 复核只读 | `tomlkit/exceptions.py` |
| exports | 复核只读 | `tomlkit/__init__.py` |
| file | 实际 worker-slot-1 | `tomlkit/toml_file.py` |
| model | 复核只读 | `tomlkit/container.py`<br/>`tomlkit/items.py`<br/>`tomlkit/toml_document.py` |
| parser | 复核只读 | `tomlkit/parser.py` |
| scanner | 复核只读 | `tomlkit/source.py`<br/>`tomlkit/toml_char.py` |
| support | 复核只读 | `tomlkit/_compat.py`<br/>`tomlkit/_types.py`<br/>`tomlkit/_utils.py` |

接口细节（provider → consumer）：

- `api → exports`：Re-export load, loads and parse directly alongside existing factories and dump functions. No wrapper changes needed.
- `api → file`：loads(string, *, allow_bom=False) accepts raw leading U+FEFF only when enabled, strips exactly one prefix and returns TOMLDocument or raises the normal parser error. TOMLFile passes content with the prefix still present.
- `errors → api`：UnexpectedCharError reports trailing input in value parsing.
- `errors → model`：Conversion, invalid string, duplicate and missing key exceptions.
- `errors → parser`：Use existing syntax and value exceptions with source positions.
- `errors → scanner`：Source.parse_error constructs located ParseError subclasses including UnexpectedCharError.
- `model → api`：Use TOMLDocument, Container, item factories, CUSTOM_ENCODERS and as_string for construction and serialization.
- `model → file`：TOMLDocument.as_string() yields document content before file-specific newline and marker handling.
- `model → parser`：Build TOMLDocument from Container, keys, items and trivia.
- `parser → api`：Parser(string).parse() receives the original input or the single-prefix-stripped remainder. Fragment APIs keep direct parser behavior.
- `scanner → parser`：Source and TOMLChar supply cursor movement, character predicates, backtracking and error positions.
- `support → api`：parse_rfc3339 supports date and time factories.
- `support → model`：decode, custom container and numeric types, wrap_method, escaping and merge_dicts support conversion and rendering.
- `support → parser`：decode feeds Source without BOM-specific changes. RFC3339 and escape helpers parse values.
