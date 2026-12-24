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
