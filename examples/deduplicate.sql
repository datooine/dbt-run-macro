WITH {{ input_ctes() }}
{{ deduplicate(
    relation=data.updates,
    partition_by='customer_id',
    order_by='updated_at DESC'
) }}
