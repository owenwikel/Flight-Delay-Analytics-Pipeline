FROM python:3.14-slim
WORKDIR /code
COPY ./requirements.txt /code/requirements.txt
RUN pip install --no-cache-dir --upgrade -r /code/requirements.txt
COPY ./app.py /code/app.py
COPY ./models /code/models
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]