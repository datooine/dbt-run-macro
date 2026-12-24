# SQL CTEs and native Relations

Use ordinary SQL CTEs to supply query results to a macro that accepts a
relation-like identifier:

```sql
WITH updates AS (
    SELECT 1 AS customer_id, 10 AS updated_at
    UNION ALL SELECT 1, 20
    UNION ALL SELECT 2, 30
),
result AS (
    {{ dbt_utils.deduplicate(
        relation='updates',
        partition_by='customer_id',
        order_by='updated_at DESC'
    ) }}
)
SELECT * FROM result
```

The macro receives `'updates'` as a string and interpolates its name into SQL.
It does not receive a native Relation or gain catalog metadata. Inspect the
macro's expected argument type before substituting a CTE name.

When a macro needs a Relation object and its properties, construct one with
native dbt Jinja:

```sql
{% set events = api.Relation.create(
    database='my-project', schema='raw', identifier='events'
) %}
SELECT * FROM {{ events }}
```

The object can be passed directly to a macro expecting a native Relation.
Constructing it does not issue a warehouse request. Quoting and available
properties follow dbt's BigQuery Relation behavior; catalog-dependent macros
remain unsupported.

The template owns all SQL composition. It can use native `var()` values,
assignments, loops, and package-qualified calls; see [templates](templates.md).
