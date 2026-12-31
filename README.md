# Vitrola

Baixa músicas e playlists do YouTube para o PC já com nome, artista, álbum, número da faixa, ano e capa gravados no arquivo.

## Como usar

1. Baixe o `Vitrola.exe` em **Releases** e abra com dois cliques. Não precisa instalar nada.
2. Cole o link de uma música ou playlist.
3. Confira a lista, corrija o que quiser e clique em **Baixar**.

As músicas vão para `Músicas\Vitrola\Artista - Álbum`. Dá para trocar a pasta na própria janela.

O Windows pode mostrar um aviso na primeira vez, porque o programa não tem assinatura digital paga.

## Como funciona

- O álbum, a ordem das faixas e a capa são conferidos no iTunes e no Deezer. Se o disco não estiver lá, a Vitrola usa os dados e a miniatura do YouTube.
- Faixas que faltam na playlist, ou que não são do disco oficial, aparecem marcadas na lista.
- MP3 em 192 kbps ou vídeo em MP4.

## Rodar pelo código

Precisa de Python 3.11 ou mais novo e do ffmpeg.

```
pip install -r requirements.txt
python vitrola.py
```

## Gerar o executável

No Windows, dê dois cliques em `compilar.bat`. O `Vitrola.exe` sai na pasta `dist`. O GitHub também compila sozinho, em **Actions**.

## Parou de baixar?

O YouTube muda com frequência e o yt-dlp precisa acompanhar. Em **Actions**, rode **Compilar Vitrola.exe** de novo, ou use o `compilar.bat`: o executável sai com a versão mais nova.

## Uso responsável

Baixe só o que você tem direito de baixar e respeite os termos do YouTube.

## Créditos e licença

Feito com [yt-dlp](https://github.com/yt-dlp/yt-dlp), [Mutagen](https://github.com/quodlibet/mutagen), [FFmpeg](https://ffmpeg.org) e [QuickJS-ng](https://github.com/quickjs-ng/quickjs). As opções de download seguem o projeto [Download-Simply-Videos-From-YouTube](https://github.com/pH-7/Download-Simply-Videos-From-YouTube), de Pierre-Henry Soria (MIT). Fonte Bricolage Grotesque (OFL).

Licença: GPL-3.0.
