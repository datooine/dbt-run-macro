WITH orders AS (
    SELECT 1 AS customer_id, 101 AS order_id, 30 AS revenue, 3 AS quantity
    UNION ALL SELECT 1, 102, 20, 0
    UNION ALL SELECT 2, 201, 18, 2
)
SELECT
    customer_id,
    order_id,
    {{ dbt_utils.generate_surrogate_key(['customer_id', 'order_id']) }} AS order_key,
    {{ dbt_utils.generate_surrogate_key(['customer_id']) }} AS customer_key,
    {{ dbt_utils.safe_divide(numerator='revenue', denominator='quantity') }} AS unit_revenue
FROM orders
WHERE quantity >= {{ var('minimum_quantity', 1) }}
