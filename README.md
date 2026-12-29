# CsvJuggler

Visualiseur de séries temporelles issues de fichiers CSV, inspiré de PlotJuggler.
Il est pensé pour les exports TwinCAT Scope et les acquisitions de mesures industrielles.

Fonctions principales :

- graphes multiples en docks, avec synchronisation de l'axe X ;
- axes Y secondaires et annotations ;
- curseurs de mesure et statistiques ;
- séries calculées ;
- export PNG, SVG et CSV.

## Installation sur un nouveau PC

### 1. Prérequis

| Outil | Version | Vérification |
|---|---|---|
| Python | 3.11 ou plus récent | `python3 --version` (Windows : `py --version`) |
| Git | toute version récente | `git --version` |

Si Python ou Git manquent, installe-les selon ton système.

**Windows**

Télécharge Python sur <https://www.python.org/downloads/>. Pendant l'installation, coche « Add python.exe to PATH ».
Télécharge Git sur <https://git-scm.com/download/win>.

**macOS**

Installe d'abord [Homebrew](https://brew.sh), puis lance :

```bash
brew install python@3.12 git
```

**Linux (Debian / Ubuntu)**

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip git libxcb-cursor0 libegl1
```

Les paquets `libxcb-cursor0` et `libegl1` sont nécessaires à Qt (PySide6) pour ouvrir une fenêtre.

### 2. Récupérer le code

```bash
git clone https://github.com/526z5b4rpk-gif/CSVJuggler.git
cd CSVJuggler
```

### 3. Créer l'environnement virtuel et installer

L'environnement virtuel `.venv` isole les dépendances du projet (PySide6, pyqtgraph, pandas, numpy) du reste du système.

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e .
```

**Windows (PowerShell)**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
```

> Si PowerShell refuse d'exécuter le script d'activation, lance une fois
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, puis recommence.

### 4. Lancer

L'environnement virtuel doit être activé (voir l'étape 3).

```bash
csvjuggler                              # rouvre le dernier projet utilisé (sauf après « Nouveau projet »)
csvjuggler mon_fichier.csv              # ouvre un CSV (détection automatique)
csvjuggler mon_fichier.csv -l essai.cjl.json   # applique un projet à ce CSV
csvjuggler --debug mon_fichier.csv      # journal détaillé dans le terminal
```

Tu peux aussi lancer le logiciel sans activer l'environnement :

- macOS / Linux : `.venv/bin/csvjuggler`
- Windows : `.venv\Scripts\csvjuggler.exe`

### 5. Mettre à jour

```bash
cd CSVJuggler
git pull
pip install -e .        # avec l'environnement activé, au cas où les dépendances ont changé
```

## Exécutable Windows (sans Python)

`CsvJuggler.exe` est un dossier autonome : Python, Qt et les bibliothèques sont dedans.
Il suffit de copier le dossier sur le PC et de lancer `CsvJuggler.exe`.

**Le plus simple : le faire construire par GitHub.**

1. Sur GitHub, onglet **Actions** → **Exécutable Windows** → **Run workflow**.
2. À la fin (environ 5 minutes), télécharger l'artefact **CsvJuggler-windows** (un `.zip`).
3. Dézipper où l'on veut (par exemple `C:\Outils\CsvJuggler`) et lancer `CsvJuggler.exe`.
   On peut l'épingler à la barre des tâches, ou l'associer aux `.csv` par clic droit → « Ouvrir avec ».

Publier une version construit aussi l'exe et le joint à la « release » GitHub correspondante :
soit en poussant une étiquette (`git tag v0.2.0 && git push --tags`), soit depuis GitHub
(**Releases** → **Draft a new release** → nouvelle étiquette `v0.2.0` → **Publish release**).
L'étiquette doit commencer par `v` ou `V`.

**Ou sur un PC Windows** où le projet est installé (voir plus haut) :

```powershell
pip install -e ".[package]"
python packaging\build_exe.py
```

Résultat : `dist\CsvJuggler\CsvJuggler.exe` et `dist\CsvJuggler-windows.zip`.
PyInstaller ne fait pas de compilation croisée : un exe Windows se construit sous Windows.

## Installation pour le développement

Pour lancer les tests et les outils qualité (pytest, pytest-qt, ruff, mypy), installe les dépendances de développement :

```bash
pip install -e '.[dev]'
```

Puis lance les commandes suivantes :

```bash
pytest                  # tests
ruff check . && ruff format --check .
mypy csvjuggler
```

Sous Linux sans écran (CI, SSH), les tests passent en mode `offscreen` : il est forcé dans `tests/conftest.py`.

Les règles du projet (architecture, conventions, décisions techniques) sont dans [DOC.md](DOC.md).

## Utilisation rapide

- **Ouvrir un CSV** : `Ctrl+O`, ou glisser-déposer le fichier sur la fenêtre.
- **Tracer une série** : glisser-la depuis l'arbre de gauche vers un graphe.
  La déposer sur la marge droite du graphe crée un axe Y secondaire.
- **Recharger le fichier** : `Ctrl+R`.
- **Projet** : `Ctrl+S` pour enregistrer, `Ctrl+L` pour ouvrir (fichiers `*.cjl.json`).
  Un projet contient les fichiers CSV utilisés, les graphes, les annotations et les séries calculées.
  Une `*` dans le titre signale des modifications non enregistrées ; à la fermeture, le logiciel propose de les enregistrer.
- **Modèle de vue** : Fichier → Enregistrer comme modèle… (`*.cjt.json`) mémorise la vue sans les données :
  graphes et leur disposition, échelles fixées, courbes (couleurs, axes, gain/offset), séries calculées et paramètres d'import.
  Fichier → Appliquer un modèle… (`Ctrl+Maj+T`) demande un CSV pour chaque fichier du modèle et reconstruit la même vue
  (nouveau projet sans titre : le modèle n'est jamais écrasé). Les axes en échelle automatique s'adaptent aux nouvelles données ;
  pour figer une échelle, la saisir dans les paramètres de l'axe. En ligne de commande : `csvjuggler essai2.csv -l vue.cjt.json`.
- **Changer de CSV dans la même fenêtre** : Fichier → Remplacer les données ▸, ou clic droit sur une série dans l'arbre →
  « Remplacer « run » par un autre CSV… ». Même structure attendue : graphes, échelles, zoom et séries calculées sont conservés ;
  les annotations suivent les fichiers.
- **Nouveau graphe** : `Ctrl+N`. Les boutons « Diviser ↔ / ↕ » partagent la zone en gardant la synchro X.
- **Mesure** :
  - `T` active le tracker ;
  - `Ctrl+B` affiche les curseurs A/B ;
  - le panneau « Mesures » affiche les statistiques, copiables en TSV.
- **Lecture X** : la barre en bas de la fenêtre déplace un curseur sur tous les graphes, avec lecture/pause.
  Sa timeline montre une ligne par fichier CSV sur l'horloge commune (clic : positionner, double-clic : cadrer sur ce fichier).
- **Annotations** : cliquer sur une icône de la barre d'annotations (sous les menus), puis dans le graphe à l'endroit voulu.
  Région X et écart Δ : glisser du début à la fin. Bulle et écart Δ : sur la courbe la plus proche. `Échap` ou clic droit pour annuler.
  La barre se déplace par sa poignée et se masque dans le menu Fenêtre. Le clic droit sur le graphe → « Ajouter une annotation » reste disponible.
  « Bulle sur une courbe » accroche le point à la courbe et affiche ses coordonnées.
  Glisser la bulle la déplace (le point reste accroché), glisser le point le fait glisser le long de la courbe.
- **Boîte à outils** (panneau de droite, menu Fenêtre) : réglages du graphe courant et de ses courbes appliqués en direct, et un bouton par type d'annotation.
  L'« Écart Δ » mesure Δx, 1/Δx et Δy entre deux points accrochés à des courbes.
- **Graphe dans sa propre fenêtre** : « Fenêtre ▾ » dans la barre du graphe → Détacher (ou double-clic sur le titre du graphe),
  Plein écran (F11, Échap pour sortir), moitié gauche/droite de l'écran, ou un autre écran. Sous Windows, la fenêtre détachée
  s'accroche comme les autres applications (glisser vers un bord de l'écran, ou Win+←/→/↑). Le bouton fermer de la fenêtre remet le graphe dans la fenêtre principale.
- **Réduire un graphe (réserve)** : bouton « Réduire » du graphe ou `Ctrl+M`. Le graphe passe en vignette dans la « Réserve », sous les graphes,
  sans rien perdre (courbes, réglages, annotations) ; il est enregistré avec le projet. Clic sur la vignette : il revient à sa place.
  Glisser la vignette sur un graphe : le placer à gauche, à droite, au-dessus, en dessous, ou en onglet (au milieu).
  Clic droit → « Fermer définitivement ». Marche aussi avec les panneaux d'indicateurs.
- **Présenter en réunion** : disposer les graphes, puis « + Vue » dans le panneau « Vues » (onglet à côté des annotations) ou `Ctrl+Maj+V`.
  Une vue retient les graphes affichés (les autres vont en réserve), leur disposition, les zooms, les courbes visibles et la position de lecture.
  Clic sur une vue : y revenir. Glisser : changer l'ordre. Clic droit : présenter à partir d'ici, remplacer, renommer, supprimer.
  `F5` passe en plein écran, sans menus ni panneaux et avec des textes agrandis : `→` / `Page suiv.` et `←` / `Page préc.` (télécommande),
  `Origine` / `Fin`, `T` pour le tracker, `Échap` pour quitter et retrouver l'écran d'avant. Sans vue enregistrée, `F5` présente l'écran actuel.
- **Annuler / Rétablir** : `Ctrl+Z` / `Ctrl+Maj+Z` (ou `Ctrl+Y`), menu Édition — annotations et réglages des graphes.
- **Fermer un fichier** : Fichier → Fermer un fichier, ou clic droit sur une série du fichier dans l'arbre. **Repartir de zéro** : Fichier → Nouveau projet (`Ctrl+Maj+N`) — ferme tout, et le logiciel ne rouvrira plus l'ancien projet au démarrage.
- **Mode sombre** : Fenêtre → Thème → Clair, Sombre ou Système.
- **Axes Y à gauche** : clic droit sur une courbe → Déplacer vers l'axe → Nouvel axe à gauche, ou dépôt d'une série sur le bord gauche du graphe.
- **Personnaliser** : clic droit sur un graphe, un axe, une courbe ou une annotation. Double-clic sur le fond pour les paramètres du graphe.

## Dépannage

| Problème | Solution |
|---|---|
| `csvjuggler: command not found` | L'environnement virtuel n'est pas activé (étape 3) ou l'installation `pip install -e .` n'a pas été faite. |
| Linux : `Could not load the Qt platform plugin "xcb"` | Installer `libxcb-cursor0` (voir les prérequis). |
| `requires a different Python` | La version de Python est trop ancienne : il faut 3.11 ou plus. |
| Accents illisibles dans un CSV | Dans le dialogue d'import, choisir l'encodage `cp1252` au lieu d'UTF-8. |
