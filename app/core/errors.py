"""Errors the API returns as {message, code, details} (the shape the frontend's ApiError reads)."""

from typing import Any


class ApiProblem(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def not_found(message: str) -> ApiProblem:
    return ApiProblem(404, 'NOT_FOUND', message)


def invalid(message: str, details: Any = None) -> ApiProblem:
    return ApiProblem(422, 'VALIDATION', message, details)
