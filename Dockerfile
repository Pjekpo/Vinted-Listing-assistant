# syntax=docker/dockerfile:1
# One image, two Lambda functions (API + SQS worker). Locally, docker-compose runs
# the same image with uvicorn instead of the Lambda runtime.
FROM public.ecr.aws/lambda/python:3.13

# Dependencies first so code changes don't invalidate the pip layer.
COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt --target ${LAMBDA_TASK_ROOT}

COPY listify/ ${LAMBDA_TASK_ROOT}/listify/

# /tmp is the only writable path on Lambda.
ENV LISTIFY_MEDIA_DIR=/tmp/media \
    LOG_FORMAT=json \
    PYTHONDONTWRITEBYTECODE=1

# Default handler; the worker function overrides this with ImageConfig.Command.
CMD ["listify.aws.handlers.api_handler"]
