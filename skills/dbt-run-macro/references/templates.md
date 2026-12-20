# Complete SQL templates

Supply the complete SQL/Jinja source to `render`, or its `.sql` file path to
the CLI. A binding exposes a package macro under its `alias`, defaulting to its
`name`. Arguments belong in ordinary Jinja calls:

```sql
SELECT
    {{ surrogate_key(field_list=['customer_id', 'order_id']) }} AS order_key,
    {{ surrogate_key(['customer_id']) }} AS customer_key,
    {{ safe_divide(numerator='revenue', denominator='quantity') }} AS unit_revenue
FROM raw.orders
WHERE quantity >= {{ data.minimum_quantity }}
```

Aliases can be called several times with different arguments and used in normal
Jinja assignments, loops, filters, and conditionals. Macro return values retain
their native Jinja types; they are not precomputed SQL fragments. Strings,
comments, and raw blocks follow normal dbt Jinja semantics.

Context is a JSON object exposed under `data`. Use `data.limit` for identifier
keys or `data['some-key']` for arbitrary keys. Context does not replace dbt
globals and does not perform automatic SQL quoting. The template controls how
values become SQL. An empty binding list permits plain SQL/Jinja templates.

## Compose input CTEs explicitly

Static `$cte` descriptors in context become generated identifier strings.
`input_ctes()` returns their definitions separated by commas, without `WITH`.
For a complete-query macro:

```sql
WITH {{ input_ctes() }}
{{ deduplicate(
    relation=data.updates,
    partition_by='customer_id',
    order_by='updated_at DESC'
) }}
```

For custom composition:

```sql
{% set ctes = input_ctes() %}
WITH {{ ctes }},
result AS (
    {{ deduplicate(data.updates, 'customer_id', 'updated_at DESC') }}
)
SELECT * FROM result
```

The helper is an ordinary callable dbt macro and can appear in assignments or
output expressions. Templates with `$cte` context must call it and emit the
definitions where valid SQL requires them. It returns an empty string when no
CTEs exist; omit the adjacent comma in that case. No `WITH`, result CTE, or
outer `SELECT` is added automatically.

Put `$cte` and `$relation` descriptors in static context. A dictionary created
inside Jinja is an ordinary Jinja value and does not register a new input.
Embedded Jinja inside context strings or CTE SQL is not evaluated again.
