# iMusic

*by HTR*

**Cole o link, aperte o botão e a música chega pronta.** O iMusic baixa músicas e playlists do YouTube para o PC com nome, artista, álbum, gênero, número da faixa, ano e capa gravados em cada arquivo. Também arruma as músicas que você já tem e converte vídeos para o iPod.

![Tela do iMusic baixando um álbum de exemplo](tela.png)

## A história

Nossa, eu tinha um iPod há 20 anos! Agora comprei outro, só que tive muita dificuldade para conseguir colocar música nele. Foi daí que criei este aplicativo.

## O que ele faz

**Baixar**

- **Reconhece o disco.** Procura álbum, ano, gênero, ordem das faixas e capa no iTunes e no Deezer. Se não achar, usa os dados e a miniatura do YouTube.
- **Mostra antes de baixar.** Você corrige nomes, troca a capa e desmarca o que não quer.
- **Avisa o que falta.** Mostra quais faixas do disco não estão na playlist e quais não são do disco.
- **Salva em três formatos.** MP3 em 192 kbps, MP4 na melhor qualidade disponível ou MP4 convertido para o seu iPod.

**Corrigir**

- **Arrume a música que você já tem.** Arraste arquivos ou uma pasta, ou escolha pelos botões. Aceita MP3, M4A, MP4, M4V, FLAC, OGG e OPUS.
- **Cada pasta vira um disco.** Músicas de discos diferentes são procuradas uma a uma.
- **Nada some.** Campo vazio não apaga o que já estava no arquivo, e o nome do arquivo não muda.

**Para iPod**

- **Arraste e pronto.** Vídeos e músicas são convertidos na hora, e os originais não mudam.
- **Escolha o aparelho.** O vídeo sai no limite de cada um:

| iPod | Vídeo até |
|---|---|
| Classic, Nano 3ª a 5ª, Touch 1ª a 3ª | 640x480 |
| Nano 7ª | 720x576 |
| Touch 4ª | 1280x720 |
| Touch 5ª a 7ª | 1920x1080 |
| iPod Video 5ª | 320x240 |

Os outros modelos (Shuffle, Mini e Nano 1ª, 2ª e 6ª) não tocam vídeo.

## Do seu jeito

O aparelho pode ser **prata** ou **preto**, as cores do iPod Classic de 7ª geração. O fundo tem três temas: **Claro**, **Escuro** e **Midnight**. O aparelho mantém sempre a mesma proporção, seja qual for o tamanho da janela.

![iMusic preto no tema Midnight](tela-midnight.png)

## Como usar

1. Baixe o `iMusic.exe` em [Releases](../../releases) e abra com dois cliques. Não precisa instalar nada.
2. Cole o link de uma música ou playlist.
3. Confira a lista e aperte **Baixar**.

Usa iTunes? Escolha a pasta `Adicionar Automaticamente ao iTunes` e tudo já entra na biblioteca. O iMusic só coloca ali o arquivo pronto.

O Windows pode mostrar um aviso na primeira vez, porque o programa não tem assinatura digital.

Se ainda não houver um executável em Releases, gere o seu: baixe o código, dê dois cliques em `compilar.bat` e pegue o `iMusic.exe` na pasta `dist`. Precisa ter o [Python](https://www.python.org/downloads/) instalado.

## Rodar pelo código

Precisa de Python 3.11 ou mais novo e do ffmpeg.

```
pip install -r requirements.txt
python imusic.py
```

## Parou de baixar?

O YouTube muda com frequência e o yt-dlp precisa acompanhar. Rode o `compilar.bat` de novo, ou **Compilar iMusic.exe** em **Actions**: o executável sai com a versão mais nova.

## Uso responsável

Projeto pessoal, sem ligação com a Apple, o YouTube ou outros programas de mesmo nome. Baixe só o que você tem direito de baixar e respeite os termos do serviço.

## Créditos e licença

Feito com [yt-dlp](https://github.com/yt-dlp/yt-dlp), [Mutagen](https://github.com/quodlibet/mutagen), [FFmpeg](https://ffmpeg.org) e [QuickJS-ng](https://github.com/quickjs-ng/quickjs). As opções de download seguem o projeto [Download-Simply-Videos-From-YouTube](https://github.com/pH-7/Download-Simply-Videos-From-YouTube), de Pierre-Henry Soria (MIT). Fonte Figtree (OFL).

Licença: GPL-3.0.
