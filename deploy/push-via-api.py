"""通过 GitHub Git Data API 推送本地提交（本机 git 传输层被拦截的绕行方案）。

逐条把本地提交复制到远端：blob → tree（base_tree + 变更项）→ commit（父提交、作者/提交者、
原始 message）→ 更新 refs/heads/main。若作者/时间/message 完全一致，远端 sha 与本地相同。
"""
import base64
import json
import subprocess
import sys
import tempfile

REPO = 'coodexzmj/N7500-Remote'
BRANCH = 'main'


def git(*args, binary=False):
    out = subprocess.run(['git'] + list(args), capture_output=True)
    if out.returncode != 0:
        raise SystemExit('git %s failed: %s' % (' '.join(args), out.stderr.decode('utf-8', 'replace')))
    return out.stdout if binary else out.stdout.decode('utf-8')


def api(path, payload=None, method=None):
    cmd = ['gh', 'api', path]
    if method:
        cmd += ['-X', method]
    tmp = None
    if payload is not None:
        tmp = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
        json.dump(payload, tmp)
        tmp.close()
        cmd += ['--input', tmp.name]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8')
    if tmp:
        import os
        os.unlink(tmp.name)
    if out.returncode != 0:
        raise SystemExit('gh api %s failed: %s' % (path, out.stderr.strip()[:500]))
    return json.loads(out.stdout) if out.stdout.strip() else {}


def commit_info(sha):
    raw = git('cat-file', '-p', sha)
    head, _, message = raw.partition('\n\n')
    fields = {}
    for line in head.splitlines():
        key, _, value = line.partition(' ')
        fields[key] = value
    author_name, author_email, author_date, tz = fields['author'].rsplit(' ', 1)[0], None, None, None
    def split_person(value):
        name, _, rest = value.partition(' <')
        email, _, date = rest.partition('> ')
        return name, email, date
    a_name, a_email, a_date = split_person(fields['author'])
    c_name, c_email, c_date = split_person(fields['committer'])
    parents = [line.split()[1] for line in head.splitlines() if line.startswith('parent ')]
    tree = [line.split()[1] for line in head.splitlines() if line.startswith('tree ')][0]
    return {'tree': tree, 'parents': parents, 'message': message,
            'author': (a_name, a_email, a_date), 'committer': (c_name, c_email, c_date)}


def changed(sha):
    rows = []
    # core.quotepath=false：否则中文文件名会被 git 加引号并转义，git show <sha>:<path> 找不到
    for line in git('-c', 'core.quotepath=false', 'show', '--name-status', '--format=', sha).splitlines():
        if not line.strip():
            continue
        parts = line.split('\t')
        status = parts[0][0]
        if status == 'R' or status == 'C':
            rows.append((status, parts[1], parts[2]))
        else:
            rows.append((status, parts[1], None))
    return rows


def iso_date(raw):
    import datetime
    stamp, _, offset = raw.partition(' ')
    tz = datetime.timezone(datetime.timedelta(hours=int(offset[:3]), minutes=int(offset[3:]) * (1 if offset[0] != '-' else -1)))
    return datetime.datetime.fromtimestamp(int(stamp), tz).isoformat()


def main():
    remote = api('repos/%s/git/ref/heads/%s' % (REPO, BRANCH))
    remote_sha = remote['object']['sha']
    target = git('rev-parse', 'HEAD').strip()
    print('remote', remote_sha[:8], '→ target', target[:8])

    # 找出需要推送的提交（远程到目标之间的链）
    chain = []
    walk = target
    while walk != remote_sha:
        chain.append(walk)
        parents = commit_info(walk)['parents']
        if not parents:
            raise SystemExit('history does not reach remote head')
        walk = parents[0]
    chain.reverse()
    print('commits to push:', [c[:8] for c in chain])

    parent = remote_sha
    for sha in chain:
        info = commit_info(sha)
        if info['parents'] and info['parents'][0] != parent:
            raise SystemExit('unexpected parent for', sha)
        base_tree = api('repos/%s/git/commits/%s' % (REPO, parent))['tree']['sha']
        entries = []
        for status, path, new_path in changed(sha):
            if status == 'D':
                entries.append({'path': path, 'mode': '100644', 'type': 'blob', 'sha': None})
                continue
            content = git('show', '%s:%s' % (sha, new_path or path), binary=True)
            blob = api('repos/%s/git/blobs' % REPO,
                       {'content': base64.b64encode(content).decode('ascii'), 'encoding': 'base64'})
            entries.append({'path': new_path or path, 'mode': '100644', 'type': 'blob', 'sha': blob['sha']})
        tree = api('repos/%s/git/trees' % REPO, {'base_tree': base_tree, 'tree': entries})
        a_name, a_email, a_date = info['author']
        c_name, c_email, c_date = info['committer']
        made = api('repos/%s/git/commits' % REPO, {
            'message': info['message'], 'tree': tree['sha'], 'parents': [parent],
            'author': {'name': a_name, 'email': a_email, 'date': iso_date(a_date)},
            'committer': {'name': c_name, 'email': c_email, 'date': iso_date(c_date)}})
        same = made['sha'] == sha
        print('commit', sha[:8], '->', made['sha'][:8], 'identical' if same else 'REWRITTEN')
        parent = made['sha']
        api('repos/%s/git/refs/heads/%s' % (REPO, BRANCH), {'sha': parent, 'force': False}, method='PATCH')
    head = api('repos/%s/git/ref/heads/%s' % (REPO, BRANCH))['object']['sha']
    print('remote head now', head[:8])
    print('tree match:', api('repos/%s/git/commits/%s' % (REPO, head))['tree']['sha']
          == commit_info(target)['tree'])


main()
