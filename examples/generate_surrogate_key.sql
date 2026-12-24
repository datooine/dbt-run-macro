WITH orders AS (
    SELECT 1 AS customer_id, 101 AS order_id
    UNION ALL SELECT 1, 102
    UNION ALL SELECT 2, 201
)
SELECT
    customer_id,
    order_id,
    {{ dbt_utils.generate_surrogate_key(field_list=['customer_id', 'order_id']) }} AS surrogate_key
FROM orders
