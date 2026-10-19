# icloud-calendar-mcp

Serveur MCP local qui permet à Claude (Claude Code, Claude Desktop, Cowork) de lire
et d'écrire dans l'agenda iCloud, via le protocole CalDAV. Les événements apparaissent
dans l'app Calendrier du Mac et de l'iPhone.

> « Bloque-moi lundi 18h-19h30 Basic Fit » → événement créé dans le calendrier Sport.

## Comment ça marche

```
Claude ──(MCP, stdin/stdout)──▶ serveur local ──(HTTPS, CalDAV)──▶ caldav.icloud.com
                                     │
                                     └── mot de passe lu dans le Trousseau macOS
```

- **Pas de service permanent** : Claude lance le serveur quand il en a besoin et
  l'arrête en se fermant. Aucun port réseau n'est ouvert.
- **CalDAV** : le protocole standard des agendas. Le même code marchera depuis le
  mini-PC Linux (seule la lecture du mot de passe sera à adapter).

| Fichier | Rôle |
|---|---|
| `server.py` | les outils que Claude voit, et la confirmation des suppressions |
| `service.py` | la logique : validation des données, préparation des modifications |
| `backend.py` | le seul fichier qui parle à iCloud |
| `events.py` | lecture/écriture du format iCalendar, dates en français |
| `recurrence.py` | événements récurrents : une occurrence ou toute la série |
| `keychain.py` | lecture du mot de passe dans le Trousseau |
| `config.py`, `created.py` | configuration, mémoire des usages des calendriers créés ou renommés |
| `confirm.py` | fenêtre de confirmation macOS |

## Outils exposés à Claude

| Outil | Rôle |
|---|---|
| `list_calendars` | calendriers, couleur actuelle, à quoi ils servent |
| `list_events` | événements d'une période (3 mois max), récurrences dépliées |
| `create_event` | crée un événement (horaire ou journée entière, lieu, notes, rappel) |
| `update_event` | modifie un événement (seuls les champs fournis), une occurrence ou toute une série |
| `delete_event` | supprime un événement, une occurrence ou une série **après ta confirmation** |
| `create_calendar` | crée un calendrier (nom, couleur, usage) |
| `rename_calendar` | renomme un calendrier (son usage le suit) |
| `set_calendar_color` | change la couleur d'un calendrier |
| `delete_calendar` | supprime un calendrier et tous ses événements **après ta confirmation** |

Tous les calendriers sont modifiables, Cours ESIEE compris.

### Événements récurrents

Une série (« Basic Fit tous les jeudis ») est un seul fichier dans iCloud. Pour la
modifier ou la supprimer, Claude précise la portée, sinon il est refusé :

- `occurrence` : une seule date (le champ `occurrence` renvoyé par `list_events`,
  c'est-à-dire la date d'origine, même si l'occurrence a été déplacée) ;
- `whole_series=true` : toute la série. Avec de nouveaux horaires, toutes les dates
  sont décalées comme l'occurrence donnée en repère (exceptions, dates exclues,
  date de fin et jour de la semaine compris).

## Sécurité : les choix et pourquoi

1. **Mot de passe dans le Trousseau, jamais dans un fichier.** Un `.env` peut partir
   sur GitHub (faute dans le `.gitignore`, `git add -f`), être lu par Claude en
   explorant le projet, ou être copié en clair dans les sauvegardes. La config refuse
   même de démarrer si une clé ressemble à un secret.
2. **Mot de passe pour app**, pas ton mot de passe Apple : révocable à tout moment
   sur appleid.apple.com. Attention, il ouvre aussi Mail et Contacts iCloud.
3. **Pas de restriction d'écriture** (choix du 19/10/2026) : plus de liste blanche
   ni de calendrier protégé. Claude peut tout modifier, Cours ESIEE compris. Le
   revers : une erreur de Claude, ou une consigne cachée dans un titre
   d'invitation, peut modifier n'importe quel événement. Les modifications ne
   demandent pas de confirmation, seules les suppressions en demandent une.
4. **Suppression confirmée par toi, pas par Claude** (événement, occurrence,
   série ou calendrier entier) : Claude ne voit que le calendrier, l'événement et
   la portée. La question t'est posée par le client (Claude Code : « Accepter » =
   supprimer, « Refuser » = garder) ou, à défaut, par une fenêtre macOS
   (« Annuler » par défaut, 2 minutes). Sans réponse : rien n'est supprimé.
5. **On supprime ce que tu as validé** : la suppression est conditionnelle (ETag).
   Si l'événement ou la série a changé entre-temps sur l'iPhone, rien n'est supprimé.
6. **Modifications sans écrasement** : une modification envoie aussi l'ETag lu ;
   si l'événement a changé ailleurs entre-temps, iCloud refuse au lieu d'écraser.
7. **Données venues de tiers** : titres et notes (invitations, ADE) sont traités
   comme des données, jamais comme des instructions. Ils sont nettoyés, tronqués,
   et ne peuvent pas injecter de ligne dans un fichier iCalendar ni de code dans
   la fenêtre AppleScript (passés en argument).
8. **Pas de path traversal** : un `event_id` comme `../autre-calendrier/x.ics`
   est refusé, il ne peut pas faire sortir du calendrier autorisé.
9. **Aucun invité ajouté** : le serveur n'ajoute jamais de participant. En revanche,
   modifier ou supprimer un événement qui a déjà des invités peut leur envoyer une
   notification (c'est iCloud qui l'envoie) : Claude doit te prévenir avant.

## Installation (sur un Mac)

```sh
brew install uv
git clone <dépôt> && cd icloud-calendar-mcp
```

1. Crée un mot de passe pour app sur appleid.apple.com (Connexion et sécurité).
2. Enregistre-le dans le Trousseau, **dans ton propre Terminal** :
   ```sh
   security add-generic-password -s icloud-calendar-mcp -a TON_APPLE_ID -w
   ```
   `-w` en dernier = saisie au clavier, rien dans l'historique. Colle le mot de passe
   (format xxxx-xxxx-xxxx-xxxx) : rien ne s'affiche, c'est normal.
3. Copie `config.example.toml` vers `~/.config/icloud-calendar-mcp/config.toml`
   et adapte-le (Apple ID, usages des calendriers).
4. Vérifie : `uv run icloud-calendar-mcp check`

### Brancher dans Claude Code

```sh
claude mcp add --scope user icloud-calendar -- \
  /opt/homebrew/bin/uv run --directory "$PWD" icloud-calendar-mcp
```

### Brancher dans Claude Desktop (et Cowork)

Dans `~/Library/Application Support/Claude/claude_desktop_config.json` :

```json
{
  "mcpServers": {
    "icloud-calendar": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["run", "--directory", "/chemin/vers/icloud-calendar-mcp", "icloud-calendar-mcp"]
    }
  }
}
```

Chemin complet vers `uv` obligatoire : Claude Desktop ne connaît pas le PATH du
terminal. Redémarre Claude Desktop ensuite.

## Tests

```sh
uv run pytest        # 128 tests, sans réseau (faux iCloud en mémoire)
```

## Désinstaller proprement

```sh
claude mcp remove icloud-calendar -s user
# Claude Desktop : retirer "icloud-calendar" de mcpServers, puis redémarrer
security delete-generic-password -s icloud-calendar-mcp
rm -rf ~/.config/icloud-calendar-mcp
uv cache clean && uv python uninstall --all
brew uninstall uv
```

Puis révoque le mot de passe pour app sur appleid.apple.com.

## Limites connues

- Passer toute une série de journée entière à horaire (ou l'inverse) : à faire
  occurrence par occurrence. Changer le jour d'une série réglée par date du mois
  (« le 15 de chaque mois ») : à faire dans l'app Calendrier.
- Créer un événement récurrent ou avec invités : pas encore possible ici.
- Supprimer le calendrier par défaut d'iCloud : refusé par iCloud lui-même.
- iCloud propose HTTP/3 (UDP), dont les connexions inactives peuvent être coupées
  en silence : le serveur force une connexion TCP.
- `caldav` 3.3.1 retire en silence `calendar-color` de ses requêtes PROPFIND
  publiques : les couleurs sont lues via une méthode interne (avec un repli).
- Lecture du mot de passe : macOS uniquement pour l'instant (sur le mini-PC
  Linux, il faudra un autre coffre, par exemple Secret Service).
