# Use a lightweight Python image
FROM python:3.12-slim

#RUN apt-get update && apt-get install --no-install-recommends -y
# Set a working directory inside the container
WORKDIR /app

# Copy the Python script into the container
#COPY / /app/

# Install required Python packages
RUN pip install --no-cache-dir morph-kgc pandas lxml rdflib

# Run the script when the container starts
CMD ["python", "/app/script.py"]