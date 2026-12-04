# -*- coding: utf-8 -*-
"""
Motor do modo TIMER do DadosOFF.

Coloca na FRENTE do vídeo uma contagem regressiva (MM:SS) sem nenhuma escrita:
fundo desfocado (foto/vídeo do nicho ou um frame do próprio criativo),
o timer grande com brilho pulsando, uma barrinha esvaziando e setas animadas
apontando pra baixo (pro botão do anúncio). Depois do 00:00 entra o vídeo.

Tudo é feito com ffmpeg + Pillow, então roda em qualquer Windows sem instalar nada.
"""
import json
import os
import random
import shutil
import subprocess
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0

AMBER = (255, 195, 77)
RED = (255, 59, 59)

IMG_EXT = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}


# ───────────────────────── sorteio do tempo ─────────────────────────
_ultimos = []


def sortear_segundos(minimo=240, maximo=600):
    """Tempo aleatório (em segundos) entre min e max, sem repetir os últimos sorteados."""
    minimo, maximo = int(minimo), int(maximo)
    if maximo < minimo:
        minimo, maximo = maximo, minimo
    for _ in range(50):
        s = random.randint(minimo, maximo)
        if s not in _ultimos:
            break
    _ultimos.append(s)
    del _ultimos[:-30]
    return s


def mmss(seg):
    return f'{seg // 60:02d}:{seg % 60:02d}'


# ───────────────────────── leitura do vídeo ─────────────────────────
def probe(ffprobe, path):
    r = subprocess.run([ffprobe, '-v', 'quiet', '-print_format', 'json',
                        '-show_streams', '-show_format', path],
                       capture_output=True, text=True, timeout=60, creationflags=_NO_WINDOW)
    d = json.loads(r.stdout or '{}')
    v = next((s for s in d.get('streams', []) if s.get('codec_type') == 'video'), None)
    a = next((s for s in d.get('streams', []) if s.get('codec_type') == 'audio'), None)
    if not v:
        raise RuntimeError('Arquivo sem vídeo')
    w, h = int(v['width']), int(v['height'])
    # vídeo de celular gravado "deitado" com rotação
    rot = 0
    for sd in v.get('side_data_list', []) or []:
        if 'rotation' in sd:
            rot = abs(int(float(sd['rotation'])))
    if rot in (90, 270):
        w, h = h, w
    num, _, den = (v.get('avg_frame_rate') or v.get('r_frame_rate') or '30/1').partition('/')
    try:
        fps = float(num) / float(den or 1)
    except Exception:
        fps = 30.0
    if not (10 <= fps <= 120):
        fps = 30.0
    dur = float(d.get('format', {}).get('duration') or v.get('duration') or 0)
    fr = v.get('r_frame_rate') or v.get('avg_frame_rate') or '30/1'
    try:
        fr_ok = 10 <= float(fr.split('/')[0]) / float((fr.split('/') + ['1'])[1] or 1) <= 120
    except Exception:
        fr_ok = False
    info = {'w': w - (w % 2), 'h': h - (h % 2), 'fps': round(fps, 3), 'dur': dur, 'audio': bool(a),
            'fps_txt': fr if fr_ok else f'{round(fps, 3)}',
            'vcodec': v.get('codec_name'), 'pix_fmt': v.get('pix_fmt'),
            'profile': (v.get('profile') or '').lower(), 'rot': rot,
            'par': (w % 2 == 0 and h % 2 == 0)}
    if a:
        info['sr'] = int(a.get('sample_rate') or 48000)
        info['ch'] = int(a.get('channels') or 2)
        info['acodec'] = a.get('codec_name')
        info['aprofile'] = (a.get('profile') or '').upper()
    return info


def pode_emendar(info):
    """Dá pra colar o timer na frente SEM re-encodar o criativo? (H.264 4:2:0 + AAC LC comum)"""
    return (info['vcodec'] == 'h264' and info['pix_fmt'] in ('yuv420p', 'yuvj420p')
            and info['rot'] == 0 and info['par']
            and info['profile'] in ('high', 'main', 'constrained baseline', 'baseline')
            and (not info['audio'] or (info.get('acodec') == 'aac' and info.get('aprofile') in ('LC', ''))))


# ───────────────────────── fonte ─────────────────────────
def _achar_fonte():
    win = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
    for nome in ('impact.ttf', 'ariblk.ttf', 'arialbd.ttf', 'segoeuib.ttf', 'arial.ttf'):
        p = os.path.join(win, nome)
        if os.path.exists(p):
            return p
    raise RuntimeError('Nenhuma fonte encontrada no Windows')


# ───────────────────────── camadas desenhadas (Pillow) ─────────────────────────
def _cover(img, w, h):
    iw, ih = img.size
    esc = max(w / iw, h / ih)
    img = img.resize((max(w, round(iw * esc)), max(h, round(ih * esc))), Image.LANCZOS)
    iw, ih = img.size
    x, y = (iw - w) // 2, (ih - h) // 2
    return img.crop((x, y, x + w, y + h))


def fundo_de_imagem(src, w, h, dst):
    img = Image.open(src).convert('RGB')
    img = _cover(img, w, h)
    # desfoca em baixa resolução (rápido e bem forte), depois volta pro tamanho
    peq = img.resize((max(8, w // 6), max(8, h // 6)), Image.BILINEAR)
    peq = peq.filter(ImageFilter.GaussianBlur(radius=max(4, w / 6 * 0.05)))
    img = peq.resize((w, h), Image.BICUBIC)
    img = ImageEnhance.Color(img).enhance(1.15)
    img = ImageEnhance.Brightness(img).enhance(0.86)
    img.save(dst, quality=92)


def vinheta(w, h, dst):
    """Escurecido + vinheta (igual ao timer feito no HyperFrames)."""
    rad = Image.radial_gradient('L')                       # 0 no centro → 255 na borda
    rad = rad.resize((round(w * 1.45), round(h * 1.25)), Image.BICUBIC)
    rx, ry = (rad.width - w) // 2, round((rad.height - h) * 0.40)
    rad = rad.crop((rx, ry, rx + w, ry + h))
    rad = rad.point(lambda v: int(min(255, 35 + v * 0.95)))
    lin = Image.linear_gradient('L').resize((w, h))        # 0 em cima → 255 embaixo
    lin = lin.point(lambda v: int(140 - v * 0.95) if v < 110 else int(max(0, (v - 150) * 1.6)))
    a = ImageChops.lighter(rad, lin)                       # máximo entre as duas máscaras
    camada = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    camada.putalpha(a)
    camada.save(dst)


def _pilula(w, h, cor, alpha=255):
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2,
                                         fill=cor + (alpha,))
    return im


def barra(bw, bh, dst_trilho, dst_cheia):
    _pilula(bw, bh, (255, 255, 255), 36).save(dst_trilho)
    grad = Image.new('RGBA', (bw, bh))
    px = grad.load()
    for x in range(bw):
        f = x / max(1, bw - 1)
        c = tuple(round(AMBER[i] + (RED[i] - AMBER[i]) * f) for i in range(3))
        for y in range(bh):
            px[x, y] = c + (255,)
    mask = _pilula(bw, bh, (255, 255, 255)).split()[3]
    grad.putalpha(mask)
    grad.save(dst_cheia)


def seta(cw, ch, esp, dst_forte, dst_fraca):
    """Chevron ▼ grosso com brilho âmbar. Versão forte e versão apagada."""
    pad = round(cw * 0.35)
    W, H = cw + pad * 2, ch + pad * 2
    base = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    l, t, r = pad, pad, pad + cw
    pts = [(l, t), (l + cw / 2, t + ch - esp * 1.05), (r, t),
           (r, t + esp), (l + cw / 2, t + ch), (l, t + esp)]
    d.polygon(pts, fill=AMBER + (255,))
    brilho = base.filter(ImageFilter.GaussianBlur(radius=cw * 0.09))
    out = Image.alpha_composite(brilho, brilho)            # brilho dobrado = glow mais forte
    out = Image.alpha_composite(out, base)
    out.save(dst_forte)
    fraca = out.copy()
    fraca.putalpha(out.split()[3].point(lambda v: int(v * 0.22)))
    fraca.save(dst_fraca)
    return W, H, pad


# ───────────────────────── montagem ─────────────────────────
def _esc(s):
    return s.replace('\\', '/').replace(':', r'\:').replace("'", r"\'")


def _rodar(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=7200,
                       creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or 'ffmpeg falhou')[-600:])


def _emendar(ffmpeg, tmp, video, saida, info):
    """Cola timer.ts + criativo (cópia direta, sem re-encodar) e grava o MP4 final."""
    mapa = ['-map', '0:v:0'] + (['-map', '0:a:0'] if info['audio'] else [])
    _rodar([ffmpeg, '-v', 'error', '-i', video] + mapa + [
        '-c', 'copy', '-bsf:v', 'h264_mp4toannexb', '-map_metadata', '-1',
        '-f', 'mpegts', '-y', 'criativo.ts'], tmp)
    with open(os.path.join(tmp, 'lista.txt'), 'w', encoding='utf-8') as f:
        f.write("file 'timer.ts'\nfile 'criativo.ts'\n")
    cmd = [ffmpeg, '-v', 'error', '-f', 'concat', '-safe', '0', '-i', 'lista.txt', '-c', 'copy']
    if info['audio']:
        cmd += ['-bsf:a', 'aac_adtstoasc']
    cmd += ['-map_metadata', '-1', '-map_chapters', '-1', '-fflags', '+bitexact',
            '-movflags', '+faststart', '-y', os.path.abspath(saida)]
    _rodar(cmd, tmp)


def montar(ffmpeg, ffprobe, video, saida, segundos, fundo=None, use_nvenc=False,
           progresso=None, cancelado=None, reencodar=True):
    """
    video     : criativo pronto
    saida     : arquivo final (timer + vídeo)
    segundos  : tempo inicial do timer (ex.: 277 = 04:37)
    fundo     : foto/vídeo do nicho; None = frame desfocado do próprio criativo
    progresso : callback(0..100)
    reencodar : True  = timer + criativo re-encodados juntos (identidade nova)
                False = só o timer é gerado; o criativo entra intacto (emenda sem re-encodar)
    """
    # o ffmpeg roda dentro da pasta temporária → caminhos absolutos
    if os.path.exists(ffmpeg):
        ffmpeg = os.path.abspath(ffmpeg)
    if os.path.exists(ffprobe):
        ffprobe = os.path.abspath(ffprobe)
    video = os.path.abspath(video)
    if fundo:
        fundo = os.path.abspath(fundo)
    info = probe(ffprobe, video)
    W, H = info['w'], info['h']
    FPS = info['fps_txt']                        # taxa exata (ex.: 30/1, 30000/1001)
    forcado = False
    if not reencodar and not pode_emendar(info):
        reencodar, forcado = True, True          # formato diferente → re-encoda pra não dar defeito
    T = int(segundos)
    SEG = T + 1                                  # +1 s segurando o 00:00
    s = min(W / 1080, H / 1350)

    tmp = tempfile.mkdtemp(prefix='dadosoff_timer_')
    try:
        shutil.copy(_achar_fonte(), os.path.join(tmp, 'fonte.ttf'))
        fonte = ImageFont.truetype(os.path.join(tmp, 'fonte.ttf'), round(300 * s))

        # fundo
        fundo_video = False
        if fundo and os.path.splitext(fundo)[1].lower() not in IMG_EXT:
            fundo_video = True
        elif fundo:
            fundo_de_imagem(fundo, W, H, os.path.join(tmp, 'fundo.jpg'))
        else:
            meio = max(0.0, info['dur'] * 0.45)
            frame = os.path.join(tmp, 'frame.jpg')
            subprocess.run([ffmpeg, '-v', 'error', '-i', video, '-ss', f'{meio:.2f}',
                            '-frames:v', '1', '-q:v', '2', '-y', frame],
                           capture_output=True, timeout=120, creationflags=_NO_WINDOW)
            if not os.path.exists(frame):
                Image.new('RGB', (W, H), (20, 12, 6)).save(frame)
            fundo_de_imagem(frame, W, H, os.path.join(tmp, 'fundo.jpg'))

        vinheta(W, H, os.path.join(tmp, 'vinheta.png'))

        # timer: posição fixa (não treme quando o número muda)
        bx0, by0, bx1, by1 = fonte.getbbox('00:00')
        tw, th = bx1 - bx0, by1 - by0
        tx = round((W - tw) / 2 - bx0)
        cy = round(H * 0.40)
        ty = round(cy - th / 2 - by0)

        # brilho do timer (desenhado numa tela menor e desfocado)
        gpad = round(70 * s)
        gw, gh = tw + gpad * 2, th + gpad * 2
        gw += gw % 2
        gh += gh % 2
        gx, gy = round((W - gw) / 2), round(cy - gh / 2)

        # barra
        bw, bh = round(620 * s), max(6, round(12 * s))
        bw += bw % 2
        bx, by = round((W - bw) / 2), round(cy + th / 2 + 60 * s)
        barra(bw, bh, os.path.join(tmp, 'trilho.png'), os.path.join(tmp, 'cheia.png'))

        # setas
        cw, chh, esp = round(200 * s), round(100 * s), round(38 * s)
        SW, SH, spad = seta(cw, chh, esp, os.path.join(tmp, 'seta.png'), os.path.join(tmp, 'seta_f.png'))
        passo = round(92 * s)
        sx = round((W - SW) / 2)
        sy0 = round(max(by + 110 * s, H * 0.64)) - spad
        if sy0 + passo * 2 + SH > H - 20:
            sy0 = H - 20 - passo * 2 - SH
        amp = round(14 * s)

        # texto do timer (expansão do drawtext, lida de arquivo → sem dor de escape)
        txt = (f'%{{eif:floor(max(0,{T}-floor(t))/60):d:2}}'
               f':%{{eif:mod(max(0,{T}-floor(t)),60):d:2}}')
        with open(os.path.join(tmp, 'timer.txt'), 'w', encoding='utf-8') as f:
            f.write(txt)

        fs = round(300 * s)
        NF = int(round(SEG * info['fps']))                       # nº de quadros do timer

        # fundo de foto: já sai com a vinheta "assada" (1 overlay de tela cheia a menos)
        if not fundo_video:
            base = Image.open(os.path.join(tmp, 'fundo.jpg')).convert('RGBA')
            base = Image.alpha_composite(base, Image.open(os.path.join(tmp, 'vinheta.png')))
            base.convert('RGB').save(os.path.join(tmp, 'fundo.jpg'), quality=92)

        # entradas: 0 criativo | 1 fundo | 2 vinheta | 3 trilho | 4 cheia | 5 seta | 6 seta fraca
        # (imagens entram UMA vez e são repetidas com o filtro loop → não relê PNG a cada quadro)
        ent = ['-i', video]
        if fundo_video:
            ent += ['-stream_loop', '-1', '-t', str(SEG), '-i', fundo]
        else:
            ent += ['-i', 'fundo.jpg']
        for p in ('vinheta.png', 'trilho.png', 'cheia.png', 'seta.png', 'seta_f.png'):
            ent += ['-i', p]

        def rep(i, extra=''):
            return f'[{i}:v]loop=loop={NF}:size=1:start=0,setpts=N/(({FPS})*TB){extra}'

        g = []
        if fundo_video:
            g.append(f'[1:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},'
                     f'scale={max(16, W // 6)}:{max(16, H // 6)},gblur=sigma=4,'
                     f'scale={W}:{H}:flags=bicubic,eq=brightness=-0.08:saturation=1.15,'
                     f'fps={FPS},setsar=1,format=yuv420p[bg0]')
            g.append(rep(2, ',format=rgba') + '[vin]')
            g.append('[bg0][vin]overlay=0:0:shortest=1[b1]')
        else:
            g.append(rep(1, f',setsar=1,format=yuv420p') + '[b1]')
        # brilho pulsando atrás dos números (feito em 1/4 do tamanho e ampliado → leve)
        q = 4
        gq_w, gq_h = max(2, gw // q), max(2, gh // q)
        g.append(f'color=c=black@0.0:s={gq_w}x{gq_h}:r={FPS}:d={SEG},format=rgba,'
                 f"drawtext=fontfile=fonte.ttf:textfile=timer.txt:fontsize={max(8, fs // q)}:"
                 f"fontcolor=0xFFB040:borderw={max(1, round(10 * s / q))}:bordercolor=0xFF4A2A:"
                 f"x={(tx - gx) // q}:y={(ty - gy) // q},gblur=sigma={max(1.5, 22 * s / q):.1f},"
                 f"scale={gw}:{gh}:flags=bicubic,colorchannelmixer=aa=0.9[glow]")
        g.append(f"[b1][glow]overlay={gx}:{gy}[b2]")
        g.append(f"[b2]drawtext=fontfile=fonte.ttf:textfile=timer.txt:fontsize={fs}:"
                 f"fontcolor=white:x={tx}:y={ty}:shadowcolor=black@0.6:"
                 f"shadowx=0:shadowy={max(2, round(8 * s))}[b3]")
        # barra esvaziando (a parte cheia desliza pra esquerda dentro do trilho)
        g.append(f'color=c=black@0.0:s={bw}x{bh}:r={FPS}:d={SEG},format=rgba[tr0]')
        g.append(rep(3) + '[trl]')
        g.append(rep(4) + '[chq]')
        g.append('[tr0][trl]overlay=0:0:format=rgb[tr1]')
        g.append(f"[tr1][chq]overlay=x='-{bw}*min(1,t/{T})':y=0:format=rgb[trk]")
        g.append(f'[b3][trk]overlay={bx}:{by}[b4]')
        # setas: 3 chevrons, as apagadas sempre, as acesas piscando em cascata + balanço
        yb = f"-{amp}*sin(2*PI*t/1.2)"
        g.append(rep(5) + ',split=3[s0][s1][s2]')
        g.append(rep(6) + ',split=3[f0][f1][f2]')
        cur = 'b4'
        for i in range(3):
            y = sy0 + passo * i
            g.append(f"[{cur}][f{i}]overlay=x={sx}:y='{y}{yb}'[c{i}a]")
            g.append(f"[c{i}a][s{i}]overlay=x={sx}:y='{y}{yb}':"
                     f"enable='lt(mod(t*1.25-{i}*0.22,1),0.42)'[c{i}b]")
            cur = f'c{i}b'
        g.append(f'[{cur}]trim=end_frame={NF},setpts=PTS-STARTPTS,format=yuv420p,setsar=1[tv]')

        # áudio: silêncio no timer, áudio original depois
        if info['audio']:
            sr, ch = info['sr'], info['ch']
            lay = 'mono' if ch == 1 else 'stereo'
            g.append(f'anullsrc=r={sr}:cl={lay},atrim=0:{SEG},asetpts=N/SR/TB[ta]')
        if reencodar:
            if info['audio']:
                g.append(f'[0:a]aresample={sr},aformat=channel_layouts={lay}[ma]')
            g.append(f'[0:v]scale={W}:{H},fps={FPS},setsar=1,format=yuv420p[mv]')
            if info['audio']:
                g.append('[tv][ta][mv][ma]concat=n=2:v=1:a=1[v][a]')
            else:
                g.append('[tv][mv]concat=n=2:v=1:a=0[v]')
            vout, aout = '[v]', '[a]'
        else:
            vout, aout = '[tv]', '[ta]'

        with open(os.path.join(tmp, 'grafo.txt'), 'w', encoding='utf-8') as f:
            f.write(';\n'.join(g))

        if use_nvenc:
            venc = ['-c:v', 'h264_nvenc', '-rc', 'constqp', '-qp', '21', '-preset', 'p4']
        else:
            venc = ['-c:v', 'libx264', '-crf', '20', '-preset', 'veryfast']
        meta = ['-map_metadata', '-1', '-map_chapters', '-1',
                '-fflags', '+bitexact', '-flags:v', '+bitexact', '-flags:a', '+bitexact']
        cmd = [ffmpeg, '-v', 'error', '-nostats', '-progress', 'pipe:1'] + ent + [
            '-filter_complex_script', 'grafo.txt', '-map', vout]
        if info['audio']:
            cmd += ['-map', aout, '-c:a', 'aac', '-b:a', '192k']
        if reencodar:
            cmd += venc + ['-pix_fmt', 'yuv420p', '-r', FPS] + meta + [
                '-movflags', '+faststart', '-y', os.path.abspath(saida)]
        else:
            # timer sozinho, no mesmo formato do criativo, em MPEG-TS (pra emendar sem re-encodar)
            perfil = {'constrained baseline': 'baseline'}.get(info['profile'], info['profile'])
            cmd += venc + ['-profile:v', perfil, '-pix_fmt', 'yuv420p', '-r', FPS]
            if info['audio']:
                cmd += ['-ar', str(info['sr']), '-ac', str(info['ch'])]
            cmd += meta + ['-f', 'mpegts', '-y', 'timer.ts']

        total = SEG + (info['dur'] if reencodar else 0)
        err_path = os.path.join(tmp, 'erro.txt')
        with open(err_path, 'w', encoding='utf-8', errors='replace') as ferr:
            p = subprocess.Popen(cmd, cwd=tmp, stdout=subprocess.PIPE, stderr=ferr,
                                 text=True, creationflags=_NO_WINDOW)
            for linha in p.stdout:
                if linha.startswith('out_time_us=') and progresso and total:
                    try:
                        us = int(linha.split('=', 1)[1])
                        progresso(max(0, min(99, round(us / 1e6 / total * 100))))
                    except ValueError:
                        pass
                if cancelado and cancelado():
                    p.kill()
            p.wait()
        if p.returncode != 0:
            with open(err_path, encoding='utf-8', errors='replace') as f:
                raise RuntimeError(f.read()[-600:] or 'ffmpeg falhou')
        if not reencodar:
            _emendar(ffmpeg, tmp, video, saida, info)
        if progresso:
            progresso(100)
        return {'segundos': T, 'w': W, 'h': H, 'reencodado': reencodar, 'forcado': forcado}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
