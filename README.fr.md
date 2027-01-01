<div align="center">

<img src="docs/pictures/icon.png" width="112" alt="L'icône de Teleloadzai">

# Teleloadzai

[English](README.md) · **Français** · [简体中文](README.zh-CN.md)

**Collez un lien, la vidéo arrive.**<br>
YouTube, Instagram, TikTok, Bilibili, Douyin, Xiaohongshu et d'autres, dans une seule application Windows.

[![Télécharger](https://img.shields.io/github/v/release/yydsyin/teleloadzai?label=t%C3%A9l%C3%A9charger&color=2ea44f)](https://github.com/yydsyin/teleloadzai/releases/latest)
![Windows 10 et 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)
[![Licence MIT](https://img.shields.io/github/license/yydsyin/teleloadzai?label=licence)](LICENSE)

[Télécharger](#télécharger) · [Fonctions](#fonctions) · [Sites](#les-sites) · [Vos cookies](#vos-cookies) · [Questions](#questions) · [Développement](#développement)

<img src="docs/pictures/fr/demo.gif" width="860" alt="Un lien est collé, la carte de la vidéo apparaît, MKV et 720p sont choisis, la vidéo est téléchargée">

<sub>Un vrai téléchargement. Seule l'attente a été coupée.</sub>

</div>

## Pourquoi

Les meilleurs programmes de téléchargement n'ont pas de fenêtre : il faut taper des commandes. Et chacun a ses points forts : yt-dlp pour la plupart des sites, d'autres pour Douyin, Kuaishou, Xiaohongshu ou les directs.

Teleloadzai réunit neuf programmes dans une seule fenêtre. Vous collez un lien, l'application choisit le bon programme, l'installe si besoin, et enregistre la vidéo.

## Télécharger

**[⬇ Télécharger la dernière version](https://github.com/yydsyin/teleloadzai/releases/latest)** (Windows 10 ou 11, gratuit)

| Fichier | Pour qui |
|---|---|
| `Teleloadzai-setup.exe` | La plupart des gens |
| `Teleloadzai.zip` | Sans installation : décompressez-le, puis ouvrez `Teleloadzai.exe` |

Teleloadzai n'est publié que sur GitHub. Ailleurs, ce sont des copies faites par d'autres : ne les utilisez pas.

**Au premier démarrage du zip**, l'application vous demande de choisir un thème et les sites que vous utilisez, puis elle télécharge leurs programmes dans son propre dossier. Il faut internet, et cela peut prendre quelques minutes, davantage sur une clé USB. Elle ne le demande qu'une fois. Depuis une clé USB, les fichiers temporaires de la fenêtre (sans vos connexions) vont dans le dossier temporaire du PC, et sont supprimés quand vous fermez l'application.

> [!NOTE]
> Windows affiche un avertissement bleu, « Windows a protégé votre ordinateur », car l'application n'a pas de signature payante. Cliquez sur **Informations complémentaires**, puis sur **Exécuter quand même**. Chaque version donne le SHA-256 des fichiers : vous pouvez les vérifier avant.

**Votre première vidéo :**

1. Ouvrez Teleloadzai et cochez les sites que vous utilisez. L'application installe leurs programmes.
2. Copiez le lien d'une vidéo, puis cliquez sur **Coller**.
3. Choisissez vidéo ou son, le format et la qualité, puis cliquez sur **Télécharger**.

## Fonctions

- **Vidéo ou son.** La vidéo en MP4, MKV, WebM, MOV ou AVI, dans les tailles qu'elle a vraiment. Le son en MP3, M4A, Opus, OGG, FLAC ou WAV, avec l'artiste, et la pochette quand le format peut la contenir.
- **Plus rapide sur certains sites.** Quand un site envoie sa vidéo en petits morceaux, l'application en prend 4 à la fois. Dans mon test sur Dailymotion : 4,7 Mo/s au lieu de 2,3. Aucun changement sur YouTube ni Bilibili.
- **Sous-titres**, dans la vidéo ou dans un fichier à part.
- **Plusieurs liens à la fois**, playlists et directs.
- **Une liste qui reste.** Fermez l'application en plein téléchargement, rouvrez-la, et continuez.
- **L'application vous prévient avant.** Un site demande une connexion, un programme a un problème aujourd'hui ? Vous le lisez avant de télécharger.
- **Des erreurs claires.** Si un téléchargement échoue, l'application dit pourquoi quand elle le sait, et propose une suite.
- **Tout reste à jour** : les programmes, et l'application elle-même, quand vous le demandez.

| Plusieurs liens à la fois | Les liens qui marchent, site par site |
|:---:|:---:|
| <img src="docs/pictures/fr/several.jpg" width="400" alt="Quatre films téléchargés en même temps en MP3"> | <img src="docs/pictures/fr/links.jpg" width="400" alt="La page d'aide : comment copier un lien YouTube"> |
| **Chaque site et ses programmes** | **Votre thème : une image, clair ou sombre** |
| <img src="docs/pictures/fr/sites.jpg" width="400" alt="La page Sites"> | <img src="docs/pictures/themes.jpg" width="400" alt="La même page avec quatre thèmes, en trois langues"> |

## Les sites

| Type | Sites |
|---|---|
| **Vidéo et réseaux sociaux** | YouTube, Instagram, TikTok, X (Twitter), Facebook, Reddit, Pinterest, Vimeo, Dailymotion, Odysee, Bluesky, LinkedIn, TED, Archive.org, Rumble, Snapchat |
| **Sites chinois et japonais** | Bilibili, Douyin, Xiaohongshu, Kuaishou, Weibo, Huya, Zhihu, Niconico |
| **Directs** | Twitch |
| **Musique** | SoundCloud, Bandcamp, Mixcloud |

**Ces 28 sites sont ceux que je teste moi-même.** En théorie, Teleloadzai prend en charge plus de 1 000 sites, car yt-dlp les connaît. Je n'ai pas testé les autres : collez le lien et essayez.

**Au 1er janvier 2027 :** Kuaishou, Reddit et Vimeo demandent une connexion, Douyin demande une visite du site depuis l'application, et Snapchat ne marche pas tant que son programme n'est pas réparé. Rumble marche certains jours et échoue d'autres jours. La page **Sites** de l'application a toujours l'état le plus récent : une vague orange veut dire « pas stable », un triangle veut dire « ne marche pas ».

**Jamais pris en charge :** Netflix, Disney+, Prime Video et Spotify. Leurs vidéos et leur musique sont protégées contre la copie, et Teleloadzai ne casse pas cette protection.

## Vos cookies

Un cookie est ce qu'un site laisse à votre navigateur pour se souvenir de votre connexion. Il est aussi privé qu'un mot de passe. Voici donc exactement ce que l'application en fait.

- **C'est votre choix.** Sans connexion, l'application n'a aucun cookie de vos comptes.
- **Vous vous connectez sur la page du site lui-même**, dans une fenêtre de l'application. Teleloadzai ne lit et ne garde jamais votre mot de passe.
- **Ils restent sur votre PC**, dans un seul fichier : `data/cookies.txt`. Le bouton **Les oublier** le supprime.
- **Ils ne sont envoyés qu'au site d'où ils viennent**, par le programme qui télécharge votre vidéo. Personne d'autre ne les reçoit, et nous n'avons aucun serveur.
- **Ils sont masqués** dans les messages de l'application et dans ses rapports d'erreur.

Ce que Teleloadzai contacte :

| Qui | Pourquoi |
|---|---|
| Le site de votre lien | Pour lire et télécharger la vidéo |
| GitHub | Les programmes, leurs mises à jour, celles de l'application, et la liste des problèmes connus |
| python.org et PyPI | Python et deux programmes, seulement si vous installez l'un d'eux |
| Microsoft | Seulement pendant l'installation, si votre PC n'a pas WebView2 |

Pas de statistiques, pas de publicité, pas de compte. Vérifiez vous-même : [`cookies.py`](teleloadzai/cookies.py) garde les cookies, [`login.py`](teleloadzai/login.py) est la fenêtre de connexion, et [`runners.py`](teleloadzai/runners.py) et [`ytdlp.py`](teleloadzai/ytdlp.py) lancent les programmes.

> [!WARNING]
> Télécharger beaucoup avec votre propre compte peut le faire suspendre. Utilisez un deuxième compte si vous le pouvez.

## Questions

<details>
<summary><b>Le pare-feu de Windows pose une question sur DouK-Downloader ou KS-Downloader. Que répondre ?</b></summary>
<br>
Refusez (<b>Annuler</b> ou <b>Bloquer</b>). Ces deux programmes, pour TikTok, Douyin et Kuaishou, ouvrent un petit serveur pendant leur travail. Teleloadzai leur parle à l'intérieur de votre PC : personne d'autre n'a besoin de les joindre. Il ne les lance que pour un téléchargement, et les arrête après.
</details>

<details>
<summary><b>Mon téléchargement a échoué. Que faire ?</b></summary>
<br>
Lisez la ligne en dessous : elle propose souvent un bouton, comme mettre à jour le programme ou en essayer un autre. Si cela échoue encore, cliquez sur l'icône de copie à côté de l'erreur et collez le rapport dans une <a href="https://github.com/yydsyin/teleloadzai/issues">nouvelle issue</a>, en français si vous voulez. Vos connexions y sont masquées.
</details>

<details>
<summary><b>Est-ce que ça marche sur Mac ou Linux ?</b></summary>
<br>
Pas aujourd'hui. Seulement sur Windows 10 et 11.
</details>

<details>
<summary><b>Puis-je vraiment télécharger n'importe quelle vidéo ?</b></summary>
<br>
Ne téléchargez que ce que vous avez le droit de télécharger : vos propres vidéos, des films libres, ou des vidéos dont l'auteur l'autorise. Respectez les règles de chaque site.
</details>

## Développement

Il faut Windows et Python 3 (testé avec 3.13).

```bash
git clone https://github.com/yydsyin/teleloadzai
cd teleloadzai
pip install -r requirements.txt
python -m teleloadzai
```

| Où | Quoi |
|---|---|
| `teleloadzai/` | Toute l'application : un petit serveur local et une page, affichée dans une fenêtre. Sa seule bibliothèque est pywebview. |
| `teleloadzai/platforms.py`, `detect.py` | Du lien au site, puis au programme |
| `teleloadzai/runners.py`, `ytdlp.py` | Comment chaque programme est lancé |
| `teleloadzai/texts/` | Les phrases, en trois langues |
| `dev/` | Les scripts qui construisent et vérifient l'application |

Un bug ? [Ouvrez une issue](https://github.com/yydsyin/teleloadzai/issues).

## Remerciements

Teleloadzai est une fenêtre. Ce sont ces programmes qui font le vrai travail, chacun sous sa propre licence :

[yt-dlp](https://github.com/yt-dlp/yt-dlp) · [FFmpeg](https://ffmpeg.org) · [gallery-dl](https://github.com/mikf/gallery-dl) · [Streamlink](https://github.com/streamlink/streamlink) · [TikTokDownloader](https://github.com/JoeanAmier/TikTokDownloader) · [KS-Downloader](https://github.com/JoeanAmier/KS-Downloader) · [XHS-Downloader](https://github.com/JoeanAmier/XHS-Downloader) · [N_m3u8DL-RE](https://github.com/nilaoda/N_m3u8DL-RE) · [yutto](https://github.com/yutto-dev/yutto)

**Merci aux personnes qui créent ces programmes et les font vivre gratuitement.** Sans elles, Teleloadzai n'existerait pas. Si l'un d'eux vous est utile, mettez une étoile à son projet.

Les films des images sont de la [Blender Foundation](https://studio.blender.org/films/) (CC BY). Les fonds et leurs auteurs sont dans [cette liste](teleloadzai/web/pictures/LICENCES.md).

## Comment l'application est faite

C'est le projet d'une seule personne. J'ai décidé ce que fait l'application, choisi les programmes et tout essayé sur de vrais sites. Le code a été écrit avec [Claude Code](https://claude.com/claude-code).

## Licence

[MIT](LICENSE)
