#!/bin/bash

# Run the Docker command with the current directory mounted
docker run --rm -v ${pwd}:/app/ morph-map