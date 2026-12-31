# Tocaí

*by HTR*

**Cole o link, aperte o botão, toca aí.** O Tocaí baixa músicas e playlists do YouTube para o PC e já entrega tudo organizado: nome, artista, álbum, número da faixa, ano e capa gravados dentro de cada arquivo.

O visual é uma homenagem aos tocadores de música de bolso dos anos 2000.

![Tela do Tocaí baixando um álbum de exemplo](tela.png)

## O que ele faz

**Baixar**

- **Reconhece o disco.** Procura álbum, ano, gênero, ordem das faixas e capa no iTunes e no Deezer. Se não achar, usa os dados e a miniatura do YouTube.
- **Mostra antes de baixar.** Você corrige nomes, troca a capa e desmarca o que não quer.
- **Avisa o que falta.** Mostra quais faixas do disco não estão na playlist e quais não são do disco.
- **Salva em três formatos.** MP3 em 192 kbps, MP4 na melhor qualidade disponível ou MP4 convertido para iPod com vídeo (H.264 até 640x480, áudio AAC).

**Corrigir tags**

- **Arrume a música que você já tem.** Arraste arquivos ou uma pasta, ou escolha pelos botões. Aceita MP3, M4A, MP4, M4V, FLAC, OGG e OPUS.
- **Cada pasta vira um disco.** Músicas de discos diferentes são procuradas uma a uma.
- **Nada some.** Campo vazio não apaga o que já estava no arquivo, e o nome do arquivo não muda.

**E tem a sua cor.** Azul, rosa, roxo ou grafite.

## Como usar

1. Baixe o `Tocai.exe` em [Releases](../../releases) e abra com dois cliques. Não precisa instalar nada.
2. Cole o link de uma música ou playlist.
3. Confira a lista e aperte **Baixar**.

O Windows pode mostrar um aviso na primeira vez, porque o programa não tem assinatura digital.

Se ainda não houver um executável em Releases, gere o seu: baixe o código, dê dois cliques em `compilar.bat` e pegue o `Tocai.exe` na pasta `dist`. Precisa ter o [Python](https://www.python.org/downloads/) instalado.

## Rodar pelo código

Precisa de Python 3.11 ou mais novo e do ffmpeg.

```
pip install -r requirements.txt
python tocai.py
```

## Parou de baixar?

O YouTube muda com frequência e o yt-dlp precisa acompanhar. Rode o `compilar.bat` de novo, ou **Compilar Tocai.exe** em **Actions**: o executável sai com a versão mais nova.

## Uso responsável

Projeto pessoal, sem ligação com o YouTube. Baixe só o que você tem direito de baixar e respeite os termos do serviço.

## Créditos e licença

Feito com [yt-dlp](https://github.com/yt-dlp/yt-dlp), [Mutagen](https://github.com/quodlibet/mutagen), [FFmpeg](https://ffmpeg.org) e [QuickJS-ng](https://github.com/quickjs-ng/quickjs). As opções de download seguem o projeto [Download-Simply-Videos-From-YouTube](https://github.com/pH-7/Download-Simply-Videos-From-YouTube), de Pierre-Henry Soria (MIT). Fonte Bricolage Grotesque (OFL).

Licença: GPL-3.0.
