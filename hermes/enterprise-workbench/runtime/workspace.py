"""Project a verified employee's text skills before starting the local agent."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from uuid import UUID

MAX_SNAPSHOT = 4 * 1024 * 1024
SLUG = re.compile(r'[a-z0-9][a-z0-9-]{0,62}[a-z0-9]|[a-z0-9]')


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f'需要当前用户独占的目录：{path}')
    return path


def parse(raw, workspace_id):
    if len(raw) > MAX_SNAPSHOT or str(UUID(workspace_id)) != workspace_id:
        raise ValueError('无效的工作区标识或响应过大')
    data = json.loads(raw)
    if data['workspace_id'] != workspace_id or not isinstance(data['skills'], list):
        raise ValueError('工作区不匹配')
    docs = {}
    for item in data['skills']:
        name, content = item['name'], item['content']
        if not SLUG.fullmatch(name) or name in docs or not isinstance(content, str) or not content.strip():
            raise ValueError('无效或重名的 Skill')
        docs[name] = content
    return docs


def verify_projection(directory, docs):
    if directory.is_symlink() or set(p.name for p in directory.iterdir()) != set(docs):
        raise ValueError('已同步的企业 Skill 被改动；不会覆盖本机文件')
    for name, content in docs.items():
        folder = directory / name
        doc = folder / 'SKILL.md'
        if (folder.is_symlink() or set(folder.iterdir()) != {doc} or not stat.S_ISREG(doc.lstat().st_mode)
                or doc.read_bytes() != content.encode()):
            raise ValueError(f'已同步的企业 Skill 被改动：{name}')


def project(root, workspace_id, docs):
    workspaces = private_dir(root / 'workspaces')
    owner = private_dir(workspaces / workspace_id)
    generations = private_dir(owner / 'company-skills')
    digest = hashlib.sha256(json.dumps(docs, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    dest = generations / digest
    if not os.path.lexists(dest):
        # A complete, immutable generation becomes visible in one rename. Empty is a valid revocation.
        with tempfile.TemporaryDirectory(dir=generations) as temp:
            pending = private_dir(Path(temp) / 'pending')
            for name, text in docs.items():
                (private_dir(pending / name) / 'SKILL.md').write_bytes(text.encode())
            pending.rename(dest)
    verify_projection(dest, docs)
    return digest


def run(workspace_id):
    raw = sys.stdin.buffer.read(MAX_SNAPSHOT + 1)
    if len(raw) > MAX_SNAPSHOT:
        raise ValueError('启动数据过大')
    envelope = json.loads(raw)
    docs = parse(json.dumps(envelope['profile'], ensure_ascii=False).encode(), workspace_id)
    session = envelope['modelSession'] or {}
    policy = {'url': envelope['origin'] + '/model/v1', 'model': session.get('model','enterprise-unavailable'),
              'models': session.get('models', ['enterprise-unavailable'])}
    # Hand only the scoped secret to the final desktop after env -i. Never put it in argv.
    read_fd, write_fd = os.pipe()
    os.write(write_fd, (session.get('access_token', 'unavailable') + '\n').encode())
    os.close(write_fd)
    os.dup2(read_fd, 0)
    os.close(read_fd)
    root = private_dir(Path.home() / 'Library/Application Support/Enterprise Workbench')
    lock = os.open(root / '.native-session.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError('请先完全退出已打开的员工工作台') from None
    generation = project(root, workspace_id, docs)
    # exec preserves both the tracked child PID and the kernel lock until native Desktop exits.
    os.set_inheritable(lock, True)
    launcher = Path(__file__).resolve().parents[2] / 'scripts/workbench/launch-macos.sh'
    os.execv(str(launcher), [str(launcher), '--employee', workspace_id, generation, json.dumps(policy)])


if __name__ == '__main__':
    os.umask(0o077)
    try:
        run(sys.argv[1])
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f'启动工作区失败：{error}')
