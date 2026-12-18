# sql-query

Lit le résultat d'une requête SQL dans le stream `records`, depuis PostgreSQL, MySQL ou MariaDB. L'action lit tout le résultat, ou seulement les lignes qui suivent celles de la dernière exécution réussie. La requête est un fichier du flow. L'action la lit dans une transaction en lecture seule et écrit un enregistrement par ligne. Elle écrit aussi un `schema.json` : les étapes suivantes vérifient chaque enregistrement avec ce schéma.

```yaml
steps:
  - id: extract
    uses: hub/sql-query@0.1
    with: {cursor: updated_at, key: [id], start: "2026-01-01", params: {country: "${inputs.country}"}}
    flow_files: {query: ["sql/customers.sql"], types: ["types/customers.yaml"]}
    secrets: {DATABASE_URL: crm_db}
    network: {allow: ["db.acme.internal:5432"]}

  - id: load
    uses: hub/hubspot-upsert@0.1
    needs: [extract]
    streams: {consumes: {contacts: extract.records}}
```

```sql
-- sql/customers.sql
SELECT c.id, c.email, c.updated_at, sum(o.amount) AS total
FROM customers c LEFT JOIN orders o ON o.customer_id = c.id
WHERE c.country = :country
GROUP BY c.id
```

## Entrées

| Entrée | Type | Usage |
|---|---|---|
| `params` | map de chaînes, non fiable | Les valeurs des paramètres de la requête (`:country`). |
| `cursor` | chaîne | Une colonne du résultat qui croît (`updated_at`) : chaque exécution lit les lignes qui suivent celles de la dernière exécution réussie. |
| `key` | liste de chaînes | Les colonnes qui identifient une ligne (`[id]`) : la clé du stream. Avec `cursor`, elles distinguent les lignes d'un même curseur. Obligatoire avec `cursor`. |
| `start` | chaîne, non fiable | Avec `cursor`, à la première exécution : les lignes à partir de ce curseur (`2026-01-01`). |
| `lookback` | entier, 0 | Avec un curseur de type date et heure : les secondes relues sous le curseur. |
| `timeout` | entier, 600 | Les secondes accordées à chaque instruction. |
| `batch_size` | entier, 10000 | Le nombre de lignes récupérées à la fois. |
| `max_rejected` | entier, 0 | Le nombre de lignes que l'étape peut rejeter avant d'échouer. |

`params` et `start` ne sont pas fiables : une valeur peut venir de la personne qui lance une exécution. L'action les lie uniquement comme paramètres de la requête. Elle ne les écrit jamais dans la requête. La requête et `params` doivent nommer les mêmes paramètres. Sinon, l'étape échoue et liste les deux. Dans un littéral de la requête, écrivez un deux-points `\:` (`'{"a"\:1}'`). Sur PostgreSQL, hors d'un littéral, `\:name` reste lu comme un paramètre. Écrivez donc une tranche de tableau `arr[lo:hi]` avec des espaces : `arr[lo : hi]`. Convertissez un paramètre avec `CAST(:country AS text)`, pas avec `:country::text`. Un nom qui commence par `cronplane_` est réservé à l'action.

## Reprendre là où la dernière exécution s'est arrêtée

Avec `cursor` et `key`, l'action enveloppe la requête. Écrivez la requête sans le curseur :

```sql
SELECT * FROM (<the query of the flow>) AS q
WHERE (q.updated_at, q.id) > (<cursor kept>, <last key kept>) OR q.updated_at IS NULL
ORDER BY q.updated_at, q.id
```

- La première exécution lit toutes les lignes, ou celles à partir de `start`.
- La clé distingue les lignes d'un même curseur : aucune ligne n'est lue deux fois, aucune n'est perdue.
- L'état de l'étape garde la dernière ligne lue : `{"cursor": "2026-11-19T10:00:00+00:00", "last_key": [3], "columns": {"cursor": "updated_at", "key": ["id"]}}`. Cronplane garde cet état uniquement si toute l'exécution réussit. Après un échec, l'exécution suivante relit les mêmes lignes.
- Une ligne sans curseur (NULL) ne vient jamais après le curseur. L'action la rejette (`cursor is null`) à chaque exécution, et la ligne compte dans `max_rejected`. Corrigez les données, ou utilisez `COALESCE` dans la requête.
- Une longue transaction peut fixer le curseur d'une ligne à son début et valider la ligne après qu'une exécution suivante a dépassé ce curseur. Cette ligne est alors perdue. `lookback` relit ce nombre de secondes sous le curseur. Donnez-lui au moins la durée de la plus longue transaction qui écrit le curseur. Les lignes relues repartent vers la destination, qui les met à jour.
- Si `cursor` ou `key` change, l'état ne s'applique plus. L'étape s'arrête et demande `cronplane state reset <flow> --step <step>`. Un changement de la requête seule garde l'état.
- Un curseur est un entier, un décimal, une date, une date et heure, ou du texte : `int2`, `int4`, `int8`, `numeric`, `date`, `timestamp`, `timestamptz`, `text`, `varchar` sur PostgreSQL ; `TINYINT` à `BIGINT`, `DECIMAL`, `DATE`, `DATETIME`, `TIMESTAMP`, `CHAR`, `VARCHAR` sur MySQL et MariaDB.
- Un index sur le curseur et la clé (`CREATE INDEX ON customers (updated_at, id)`) permet à la base de données de lire uniquement les nouvelles lignes. PostgreSQL applique la condition avant un `GROUP BY` de la requête.

## Secrets

| Secret | Usage |
|---|---|
| `DATABASE_URL` | PostgreSQL : `postgresql://user:password@host:port/database` (ou `postgres://`), options `sslmode`, `sslrootcert=system`, `application_name`. MySQL et MariaDB : `mysql://user:password@host:port/database?charset=utf8mb4`, options `charset=utf8mb4` et `sslmode=verify-full` (TLS, avec vérification du certificat par les autorités du système et le nom d'hôte). L'action choisit le driver : elle refuse une URL qui en nomme un (`postgresql+psycopg://`). Elle refuse toute autre option. Le mot de passe est masqué. Utilisez un compte qui peut uniquement lire. |

## Fichiers du flow

| Ensemble | Usage |
|---|---|
| `query` | Un fichier `.sql` : la requête. Obligatoire. |
| `types` | Un fichier `.yaml` ou `.json` : les corrections des types de colonnes. Facultatif. |

## Sorties et stream

| Sortie | Type |
|---|---|
| `rows` | entier : les enregistrements écrits |
| `rejected` | entier : les lignes rejetées |

Le stream `records` contient un enregistrement par ligne. Le type de chaque colonne vient du driver :

| PostgreSQL | JSON Schema (chacun avec `"null"`) |
|---|---|
| `int2`, `int4`, `int8` | `integer` |
| `numeric`, `float4`, `float8` | `number` (exact jusqu'à 15 chiffres significatifs) |
| `bool` | `boolean` |
| `text`, `varchar(n)`, `char(n)`, `uuid` | `string` (`maxLength: n`) |
| `timestamptz` | `string`, `format: date-time` |
| `timestamp`, `date`, `time`, `timetz` | `string` |
| `json`, `jsonb` | toute valeur |
| `<type>[]` | `array` de ce type |

| MySQL, MariaDB | JSON Schema (chacun avec `"null"`) |
|---|---|
| `TINYINT`, `SMALLINT`, `MEDIUMINT`, `INT`, `BIGINT`, `YEAR` | `integer` |
| `TINYINT(1)`, `BOOLEAN` | `boolean` (0 et 1 ; une autre valeur rejette sa ligne) |
| `DECIMAL`, `FLOAT`, `DOUBLE` | `number` |
| `CHAR`, `VARCHAR`, `TEXT`, `ENUM`, `SET` | `string` |
| `DATE`, `DATETIME`, `TIMESTAMP`, `TIME` | `string` (`TIME` sous la forme `-01:30:00`) |
| `JSON` | toute valeur sur MySQL ; du texte sur MariaDB, où `JSON` est un `LONGTEXT` |

Un autre type (`interval`, `bytea`, `BLOB`, `BINARY`, `BIT`, géométries) arrête l'étape. Convertissez la colonne dans la requête (`zone::text AS zone`, `CAST(zone AS CHAR) AS zone`), ou donnez son type dans le fichier des types. Une valeur sans forme JSON (`NaN`) rejette sa ligne.

Sur MySQL et MariaDB, la session est en lecture seule. Chaque instruction s'arrête après `timeout` (`max_execution_time` sur MySQL, pour `SELECT` ; `max_statement_time` sur MariaDB). Un `DATETIME` ou un `TIMESTAMP` n'a pas de fuseau horaire : les enregistrements et l'état le gardent tel que le serveur le donne.

## Fichier des types

Le fichier des types donne le schéma de certaines colonnes. Les autres colonnes gardent le type du driver. Le fichier utilise les mots-clés de JSON Schema que les bibliothèques lisent : `type`, `properties`, `required`, `additionalProperties`, `items`, `minItems`, `maxItems`, `enum`, `minLength`, `maxLength`, `minimum`, `maximum`, `format: date-time`.

```yaml
columns:
  email: {type: string, maxLength: 255}            # never NULL: no "null" in type
  siret: {type: [string, "null"], minLength: 14, maxLength: 14}
  total: {type: [string, "null"]}                  # more than 15 digits
```

Une colonne décimale (`numeric`, `DECIMAL`) donnée comme chaîne garde tous ses chiffres : `"12345678901234567.89"`.

Le fichier est lu en YAML 1.2. L'action refuse un `yes`, `no`, `on` ou `off` sans guillemets, car YAML 1.1 le lit comme un booléen. Mettez la valeur entre guillemets. Une colonne du fichier que la requête ne donne pas arrête l'étape.

Une ligne qui ne correspond pas au schéma est rejetée. Elle va dans `rejected/records/<step>/` avec la raison, et compte dans `max_rejected`.

## Réseau

L'étape doit donner `network: {allow: [...]}` avec l'hôte et le port de la base de données. Sans cette ligne, l'étape s'arrête et indique la ligne à ajouter. L'action se connecte uniquement à une adresse de cet hôte.

## Vérifier l'action

```sh
export CRONPLANE_BIN=/path/to/cronplane
uv run --project <kit>/python cronplane-kit check .
```

Pour son niveau d'intégration, le kit démarre les serveurs PostgreSQL, MySQL et MariaDB de `tests/compose.yaml`. Il exécute les tests qui ont besoin de ces serveurs (marqués `integration`) et les flows de `tests/flows`, puis arrête les serveurs. Avec `--services running`, le kit ne touche pas aux serveurs : ils écoutent déjà. `POSTGRES_URL` donne un autre PostgreSQL aux tests. `SQL_QUERY_MYSQL_SERVERS` donne les serveurs à tester (`mysql,mariadb`).
