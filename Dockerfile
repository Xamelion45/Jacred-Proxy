FROM python:3.9-slim

WORKDIR /app

COPY jacred_torznab_proxy.py .

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

EXPOSE 5002

CMD ["python", "jacred_torznab_proxy.py"]