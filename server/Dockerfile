FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY flm_server.py .
ENV PORT=8080 FLM_DATA=/data
EXPOSE 8080
CMD ["python", "flm_server.py"]
