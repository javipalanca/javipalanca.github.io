from .message import MessageBase


class BaseTemplate:
    """Templates can be combined with ``&``, ``|``, ``^`` and ``~``."""

    def match(self, message):
        raise NotImplementedError

    def __and__(self, other):
        return ANDTemplate(self, other)

    def __or__(self, other):
        return ORTemplate(self, other)

    def __xor__(self, other):
        return XORTemplate(self, other)

    def __invert__(self):
        return NOTTemplate(self)


class Template(BaseTemplate, MessageBase):
    def match(self, message):
        return MessageBase.match(self, message)

    def __str__(self):
        text = (
            f'<template to="{self.to}" from="{self.sender}" '
            f'thread="{self.thread}" metadata={self.metadata}>'
        )
        if self.body:
            text += "\n" + self.body + "\n"
        return text + "</template>"


class ANDTemplate(BaseTemplate):
    def __init__(self, a, b):
        self.a, self.b = a, b

    def match(self, message):
        return self.a.match(message) and self.b.match(message)


class ORTemplate(BaseTemplate):
    def __init__(self, a, b):
        self.a, self.b = a, b

    def match(self, message):
        return self.a.match(message) or self.b.match(message)


class XORTemplate(BaseTemplate):
    def __init__(self, a, b):
        self.a, self.b = a, b

    def match(self, message):
        return self.a.match(message) != self.b.match(message)


class NOTTemplate(BaseTemplate):
    def __init__(self, a):
        self.a = a

    def match(self, message):
        return not self.a.match(message)
