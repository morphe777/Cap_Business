# Guide de Cap Business

Cap Business affiche des pages HTML et garde toutes leurs versions. Les pages s'écrivent ici, par ces outils. L'application elle-même (affichage, écran Versions, MCP) ne se modifie pas par MCP : une page cassée ne peut donc jamais empêcher de revenir en arrière.

## Méthode

1. `list_pages`, puis `read_page` : garder la valeur `version`.
2. Petit changement : `edit_page`. Refonte : `replace_page`. Dans les deux cas, donner la `version` lue et un résumé clair, en français : il s'affiche dans l'écran Versions.
3. Après l'écriture, la page se met à jour seule à l'écran. Attendre quelques secondes, puis lire `last_error` : une erreur de script n'est connue que si la page est ouverte dans un navigateur.
4. En cas de problème : `list_versions`, puis `restore_version`.

- « La page a changé depuis la lecture » : relire la page, puis refaire le changement sur la nouvelle version. Raison : ne jamais écraser un changement fait ailleurs.
- Un refus ne modifie rien et dit pourquoi.

## Limites d'une page, et leurs raisons

Le code des pages est écrit par une IA : l'application le traite comme non fiable et l'isole.

| Limite | Raison | À faire |
|---|---|---|
| Un seul fichier HTML, qui commence par `<!doctype html>` | La page doit marcher sans rien chercher ailleurs | Style dans `<style>`, script dans `<script>` |
| {max_pages} pages au maximum, {max_page} Ko chacune | L'application reste simple et rapide | Alléger, ou réunir deux pages |
| Aucune ressource externe : ni CDN, ni police ou image en ligne, ni `fetch` | Une page ne doit joindre ni internet ni une autre application du réseau : elle pourrait y envoyer des données | Tout écrire dans la page. Images et polices en `data:` seulement, dessins en SVG dans la page |
| Pas d'attribut `onclick=`, `onchange=`, etc. | Seuls les scripts exacts de la page sont autorisés, par leur empreinte. Sans cela, une page pouvait contourner l'isolation par un sous-cadre | `addEventListener` dans un `<script>` |
| Pas de `eval`, de `new Function`, ni de script créé par un script | Même raison | Écrire le code directement |
| Pas d'`iframe`, `object`, `embed`, `base`, ni de redirection | Même raison | Une autre page, ou un lien |
| Pas de formulaire envoyé, `alert`, `confirm`, `prompt`, ni téléchargement | Le cadre isolé les bloque | Boutons et messages dans la page |
| Pas de `localStorage`, `sessionStorage`, cookies, IndexedDB | Le cadre n'a pas d'origine : le navigateur les refuse | `cap.set` et `cap.get` |
| WebRTC est retiré | Il permettait d'envoyer des données sur le réseau malgré l'isolation | Aucun équivalent |

Le nom d'une page (`slug`) : minuscules, chiffres et tirets, 40 caractères au plus. Les onglets suivent l'ordre alphabétique de ces noms : préfixer par un chiffre (`1-plan`, `2-kpi`) pour choisir l'ordre. Le texte de l'onglet est la balise `<title>`.

## Données : jalons cochés, valeurs des KPI

Les données sont à part du code. Raison : revenir à une ancienne version d'une page ne décoche aucun jalon. Ne jamais écrire dans le HTML une valeur qui doit survivre.

Dans la page :

```js
const fait = await cap.get("jalon.offre");     // null si la clé n'existe pas
const tout = await cap.get();                  // toutes les données
await cap.set("jalon.offre", true);            // null efface la clé
cap.onChange((cle, valeur) => {{ /* ... */ }});   // changement fait par la page, un autre onglet ou le MCP
await cap.open("https://example.com");         // nouvel onglet
```

| Limite | Raison |
|---|---|
| Clé : minuscules, chiffres, `.`, `-`, `_`, 64 caractères au plus | Clés simples à relire dans le journal |
| Valeur : texte de {max_text} caractères au plus, nombre, vrai ou faux. Ni liste ni objet | Chaque changement est journalisé avec l'ancienne et la nouvelle valeur. Pour une série, une clé par point : `kpi.ca.2027-01` |
| {max_data} Ko au total, {max_changes} changements par minute | Une page en boucle ne doit pas remplir le disque |
| `cap.set` à chaque action, jamais au chargement | Sinon l'ouverture de la page écrase la valeur du jour |
| `cap.open` : `https:` et `obsidian:` seulement, et seulement pendant un clic | Sans clic, une page pourrait envoyer des données dans une adresse |

- Un lien ordinaire `<a href="https://...">` passe tout seul par `cap.open`.
- Pour une ancienne version affichée en aperçu, `cap.set` ne fait rien : une vieille page ne change pas les données du jour.
- Par MCP : `read_data` et `change_data`. Supprimer ou renommer une clé fait perdre sa valeur aux pages qui l'utilisent : prévenir avant.

## Apparence

- Français, formulations neutres, sans tutoiement, sauf demande contraire.
- Lisible sur téléphone (375 px) et ordinateur, de jour et de nuit : `color-scheme: light dark` et `prefers-color-scheme`. Inclure `<meta name="viewport" content="width=device-width, initial-scale=1">`.
- L'application affiche déjà une barre avec les onglets : pas de menu entre pages dans la page.

## Modèle minimal

```html
<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Plan</title>
<style>:root {{ color-scheme: light dark }} body {{ font: 16px/1.6 system-ui; margin: 24px }}</style>
</head>
<body>
<label><input type="checkbox" data-cle="jalon.offre"> Offre publiée</label>
<script>
const cases = [...document.querySelectorAll("[data-cle]")];
const montrer = (cle, valeur) => {{
  const c = cases.find((x) => x.dataset.cle === cle);
  if (c) c.checked = valeur === true;
}};
cap.onChange(montrer);
for (const c of cases) {{
  cap.get(c.dataset.cle).then((v) => montrer(c.dataset.cle, v));
  c.addEventListener("change", () => cap.set(c.dataset.cle, c.checked));
}}
</script>
</body>
</html>
```

## Clés de données utilisées en ce moment

{keys}
