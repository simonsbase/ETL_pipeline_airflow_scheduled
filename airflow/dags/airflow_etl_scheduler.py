from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.bash import BashOperator
from airflow.operators.empty import EmptyOperator
from airflow.utils.task_group import TaskGroup

PROJECT_ROOT = os.environ.get('PROJECT_ROOT', '/opt/airflow/ETL_pipeline_airflow_scheduled')

DEFAULT_TASK_ENV = {
    'PYTHONPATH': PROJECT_ROOT,
    'PROJECT_ROOT': PROJECT_ROOT,
}


def run_python_script(task_id: str, working_dir: str, script_path: str) -> BashOperator:
    """Run one ETL_pipeline_airflow_scheduled Python script from a controlled working directory."""
    return BashOperator(
        task_id=task_id,
        bash_command=(
            'set -euo pipefail\n'
            f'cd "{PROJECT_ROOT}/{working_dir}"\n'
            f'python "{script_path}"'
        ),
        env=DEFAULT_TASK_ENV,
        append_env=True,
    )


def run_project_root_script(task_id: str, script_path: str) -> BashOperator:
    """Run one Python script from the ETL_pipeline_airflow_scheduled root."""
    return BashOperator(
        task_id=task_id,
        bash_command=(
            'set -euo pipefail\n'
            f'cd "{PROJECT_ROOT}"\n'
            f'python "{script_path}"'
        ),
        env=DEFAULT_TASK_ENV,
        append_env=True,
    )


def check_minio_connection() -> BashOperator:
    """Fail early if the Airflow container cannot reach MinIO."""
    return BashOperator(
        task_id='check_minio_connection',
        bash_command=(
            'set -euo pipefail\n'
            'python - <<\'PY\'\n'
            'import os\n'
            'import socket\n'
            "endpoint = os.environ.get('MINIO_ENDPOINT', 'host.docker.internal:9000')\n"
            "host, port = endpoint.split(':')\n"
            'with socket.create_connection((host, int(port)), timeout=10):\n'
            "    print(f'MinIO is reachable at {endpoint}')\n"
            'PY'
        ),
        env=DEFAULT_TASK_ENV,
        append_env=True,
    )


with DAG(
        dag_id='airflow_etl_scheduler',
        description='TPC-H lakehouse ETL pipeline: bronze -> silver -> gold -> marts -> DuckDB warehouse',
        start_date=datetime(2026, 5, 20),
        schedule=None,
        catchup=False,
        default_args={
            'owner': 'jinheng',
            'retries': 1,
            'retry_delay': timedelta(minutes=2),
        },
        tags=['portfolio', 'data-engineering', 'duckdb', 'minio', 'tpch'],
) as dag:
    start = EmptyOperator(task_id='start')
    end = EmptyOperator(task_id='end')

    minio_ready = check_minio_connection()

    with TaskGroup(group_id='bronze_to_silver') as bronze_to_silver:
        process_region = run_python_script(
            'process_region',
            'bronze_to_silver',
            'processing_tables/processing_region.py',
        )
        process_nation = run_python_script(
            'process_nation',
            'bronze_to_silver',
            'processing_tables/processing_nation.py',
        )
        process_supplier = run_python_script(
            'process_supplier',
            'bronze_to_silver',
            'processing_tables/processing_supplier.py',
        )
        process_customer = run_python_script(
            'process_customer',
            'bronze_to_silver',
            'processing_tables/processing_customer.py',
        )
        process_part = run_python_script(
            'process_part',
            'bronze_to_silver',
            'processing_tables/processing_part.py',
        )
        process_partsupp = run_python_script(
            'process_partsupp',
            'bronze_to_silver',
            'processing_tables/processing_partsupp.py',
        )
        process_orders = run_python_script(
            'process_orders',
            'bronze_to_silver',
            'processing_tables/processing_orders.py',
        )
        process_lineitem = run_python_script(
            'process_lineitem',
            'bronze_to_silver',
            'processing_tables/processing_lineitem.py',
        )

    with TaskGroup(group_id='silver_to_gold_dimensions') as silver_to_gold_dimensions:
        build_dim_region = run_python_script(
            'build_dim_region',
            'silver_to_gold',
            'processing_tables/processing_dim_region.py',
        )
        build_dim_nation = run_python_script(
            'build_dim_nation',
            'silver_to_gold',
            'processing_tables/processing_dim_nation.py',
        )
        build_dim_customer = run_python_script(
            'build_dim_customer',
            'silver_to_gold',
            'processing_tables/processing_dim_customer.py',
        )
        build_dim_supplier = run_python_script(
            'build_dim_supplier',
            'silver_to_gold',
            'processing_tables/processing_dim_supplier.py',
        )
        build_dim_part = run_python_script(
            'build_dim_part',
            'silver_to_gold',
            'processing_tables/processing_dim_part.py',
        )
        build_dim_partsupp = run_python_script(
            'build_dim_partsupp',
            'silver_to_gold',
            'processing_tables/processing_dim_partsupp.py',
        )

    build_fact_sales = run_python_script(
        'build_fact_sales',
        'silver_to_gold',
        'processing_tables/processing_fact_sales.py',
    )

    with TaskGroup(group_id='gold_marts') as gold_marts:
        build_mart_monthly_sales = run_python_script(
            'build_mart_monthly_sales',
            'silver_to_gold',
            'processing_tables/processing_mart_monthly_sales.py',
        )
        build_mart_product_performance = run_python_script(
            'build_mart_product_performance',
            'silver_to_gold',
            'processing_tables/processing_mart_product_performance.py',
        )
        build_mart_sales_each_region = run_python_script(
            'build_mart_sales_each_region',
            'silver_to_gold',
            'processing_tables/processing_mart_sales_each_region.py',
        )
        build_mart_supplier_performance = run_python_script(
            'build_mart_supplier_performance',
            'silver_to_gold',
            'processing_tables/processing_mart_supplier_performance.py',
        )

    export_to_warehouse = run_project_root_script(
        'export_to_warehouse',
        'export_from_gold_to_warehouse.py',
    )

    start >> minio_ready

    minio_ready >> bronze_to_silver

    process_region >> [build_dim_region, build_dim_nation, build_dim_customer, build_dim_supplier]
    process_nation >> [build_dim_nation, build_dim_customer, build_dim_supplier]
    process_customer >> build_dim_customer
    process_supplier >> build_dim_supplier
    process_part >> build_dim_part
    process_partsupp >> build_dim_partsupp
    [process_orders, process_lineitem] >> build_fact_sales

    build_fact_sales >> build_mart_monthly_sales
    [build_fact_sales, build_dim_part] >> build_mart_product_performance
    [build_fact_sales, build_dim_customer] >> build_mart_sales_each_region
    [build_fact_sales, build_dim_supplier] >> build_mart_supplier_performance

    gold_marts >> export_to_warehouse >> end
